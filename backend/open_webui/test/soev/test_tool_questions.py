"""[Claude] GRA-892: the agent asks before a tool call that changes data; Open WebUI shows a card and sends the answer.

The turns run against the authenticated fake relay as `test_agent_v2.py` does: the fake records a `request`, leaves
the thread `waiting` with the request in `status.pending`, and accepts only `{answering, input: {approve}}`.
"""

import asyncio
import copy
import json
from typing import Any

import pytest
from open_webui.soev import threads, tool_questions
from open_webui.test.soev import test_agent_v2
from open_webui.test.soev.test_agent_v2 import Chat, content
from open_webui.utils import agent_v2
from starlette.responses import JSONResponse, StreamingResponse

chat = test_agent_v2.chat
SERVER = '00000000-0000-4000-8000-000000000031'
ARGUMENTS = {'title': 'Dentist', 'date': '2026-12-03'}
# The MCP group soev-api gives the turn: a short name that holds an underscore, one reading and one writing tool.
GROUP = {
    'kind': 'mcp',
    'source': SERVER,
    'revision': 'r1',
    'group': 'my_cal',
    'tools': [
        {
            'source': SERVER,
            'revision': 'r1',
            'name': 'list_events',
            'server_name': 'list-events',
            'description': 'List the events of a day.',
            'input_schema': {'type': 'object'},
            'read_only_hint': True,
        },
        {
            'source': SERVER,
            'revision': 'r1',
            'name': 'add_event',
            'server_name': 'add-event',
            'description': 'Add an event to the calendar.',
            'input_schema': {'type': 'object'},
            'read_only_hint': False,
        },
    ],
}
EXPECTS = {
    'type': 'object',
    'properties': {'approve': {'type': 'boolean'}},
    'required': ['approve'],
    'additionalProperties': False,
}


def request(call_id: str = 'c2', name: str = 'my_cal_add_event', arguments: dict | None = None) -> tuple[str, dict]:
    call = {'id': call_id, 'name': name, 'arguments': arguments or ARGUMENTS, 'translated': []}
    return ('request', {'kind': 'approval', 'about': None, 'expects': EXPECTS, 'call': call})


WAITING = ('state', {'state': 'waiting'})
# opened 1, input 2, model_output 3, tool_output 4, request 5: the question is `root:4`.
ASKING = [
    (
        'model_output',
        {
            'content': '',
            'tool_calls': [
                {'id': 'c1', 'name': 'my_cal_list_events', 'arguments': {'date': '2026-12-03'}},
                {'id': 'c2', 'name': 'my_cal_add_event', 'arguments': ARGUMENTS},
            ],
        },
    ),
    ('tool_output', {'call_id': 'c1', 'elements': [], 'data': 'No events.'}),
    request(),
    WAITING,
]
QUESTION = 'root:4'
CARD = {
    'id': QUESTION,
    'call': {'id': 'c2', 'name': 'my_cal_add_event', 'arguments': ARGUMENTS},
    'source': SERVER,
    'server': 'my_cal',
    'tool': 'add-event',
    'description': 'Add an event to the calendar.',
    'also': [],
}


def effect(request_seq: int, intent_seq: int, **result: Any) -> list[tuple[str, dict]]:
    return [
        ('effect_intent', {'kind': 'my_cal_add_event', 'args': ARGUMENTS, 'request_seq': request_seq}),
        ('effect_result', {'intent_seq': intent_seq, 'data': None, 'error': None, 'unknown': False, **result}),
    ]


async def ask(chat: Chat, message_id: str = 'a1', parent: str | None = None) -> list[dict]:
    chat.api.chat.injected = {'tool_sources': [GROUP]}
    chat.api.chat.turns.append(copy.deepcopy(ASKING))
    return await chat.turn('Put the dentist in my calendar', message_id, parent, features={'tool_source_ids': [SERVER]})


async def answer(chat: Chat, approve: bool, message_id: str = 'a1', question: str = QUESTION, **metadata: Any):
    """The answer's chunks, or the one refusal it got before soev-api accepted it, with its HTTP status."""
    async with asyncio.timeout(8):
        response = await agent_v2.answer_agent_v2(
            {'chat_id': 'chat', 'message_id': message_id, 'user_id': 'alice', **metadata},
            answering=question,
            approve=approve,
        )
    if isinstance(response, JSONResponse):
        return response.status_code, json.loads(response.body)
    assert isinstance(response, StreamingResponse)
    async with asyncio.timeout(8):
        raw = ''.join([part async for part in response.body_iterator])
    assert raw.endswith('data: [DONE]\n\n')
    return 200, [
        json.loads(line[6:]) for line in raw.splitlines() if line.startswith('data: ') and line != 'data: [DONE]'
    ]


def questions(chat: Chat) -> list[Any]:
    return [event['data']['question'] for event in chat.socket if event['type'] == 'chat:message:question']


def statuses(chat: Chat, call_id: str) -> list[dict]:
    return [
        event['data'] for event in chat.socket if event['type'] == 'status' and event['data'].get('call_id') == call_id
    ]


def answers(chat: Chat) -> list[tuple[str, dict | None]]:
    return [(path, body) for path, body in chat.mutations() if body and 'answering' in body]


@pytest.mark.asyncio
async def test_a_question_closes_the_stream_as_a_card_on_the_message(chat: Chat) -> None:
    chunks = await ask(chat)
    assert not [chunk for chunk in chunks if 'error' in chunk]
    assert questions(chat) == [CARD]
    assert chat.messages['chat', 'a1']['question'] == CARD
    # The call it asks about waits for the answer; the turn is not shown as a bare `waiting` line.
    assert statuses(chat, 'c2')[-1] == {
        'action': 'my_cal_add_event',
        'description': 'Waiting for your answer: {{tool}}',
        'tool': 'my_cal_add_event',
        'call_id': 'c2',
        'done': True,
    }
    assert not [
        event for event in chat.socket if event['type'] == 'status' and event['data'].get('description') == 'waiting'
    ]
    assert chat.bookmark('a1') == {'thread_id': 'thr-1', 'position': 5}


def test_the_card_matches_the_whole_called_name_against_the_turns_servers() -> None:
    tools = tool_questions.offered_tools({'tool_sources': [GROUP, {**GROUP, 'group': 'my', 'source': 'other'}]})
    # `my_cal_add_event` is `my_cal` + `add_event`; `my` offers `my_add_event` and `my_list_events` only.
    assert tools['my_cal_add_event']['server'] == 'my_cal'
    assert tools['my_add_event']['server'] == 'my'
    frame = {'id': 'root:4', 'type': 'request', 'payload': {'kind': 'approval', 'call': CARD['call']}}
    assert tool_questions.card(frame, tools) == CARD
    unknown = {**frame, 'payload': {'kind': 'approval', 'call': {**CARD['call'], 'name': 'other_tool'}}}
    assert tool_questions.card(unknown, tools) == {
        **CARD,
        'call': {**CARD['call'], 'name': 'other_tool'},
        'source': None,
        'server': None,
        'tool': 'other_tool',
        'description': '',
    }
    assert tool_questions.card({**frame, 'payload': {'kind': 'clarification'}}, tools) is None


@pytest.mark.asyncio
async def test_yes_answers_the_question_by_its_id_and_streams_on_in_the_same_message(chat: Chat) -> None:
    await ask(chat)
    chat.socket.clear()
    # The answer's input is position 6 (seq 5), its intent seq 6: the request was seq 4.
    chat.api.chat.turns.append([*effect(4, 6, data='Event added.'), ('model_output', {'content': 'Added it.'})])
    status, chunks = await answer(chat, True)
    assert status == 200
    assert answers(chat) == [('/v1/chat/threads/thr-1/inputs', {'answering': QUESTION, 'input': {'approve': True}})]
    assert content(chunks) == 'Added it.'
    # The card goes once soev-api accepted the answer; the call then runs and is done.
    assert questions(chat) == [None]
    assert chat.messages['chat', 'a1']['question'] is None
    assert [(line['description'], line['done']) for line in statuses(chat, 'c2')] == [
        ('Running {{tool}}…', False),
        ('Ran {{tool}}', True),
    ]
    assert chat.bookmark('a1') == {'thread_id': 'thr-1', 'position': 9}


@pytest.mark.asyncio
async def test_no_answers_false_and_shows_the_call_as_declined(chat: Chat) -> None:
    await ask(chat)
    chat.socket.clear()
    chat.api.chat.turns.append([('model_output', {'content': 'I did not add it.'})])
    status, chunks = await answer(chat, False)
    assert status == 200
    assert answers(chat) == [('/v1/chat/threads/thr-1/inputs', {'answering': QUESTION, 'input': {'approve': False}})]
    assert content(chunks) == 'I did not add it.'
    assert questions(chat) == [None]
    assert [(line['description'], line['done']) for line in statuses(chat, 'c2')] == [('You declined {{tool}}', True)]


@pytest.mark.asyncio
async def test_an_outcome_nobody_knows_is_shown_as_unknown(chat: Chat) -> None:
    await ask(chat)
    chat.socket.clear()
    chat.api.chat.turns.append([*effect(4, 6, unknown=True), ('model_output', {'content': 'Not sure.'})])
    await answer(chat, True)
    assert [line['description'] for line in statuses(chat, 'c2')] == ['Running {{tool}}…', 'Outcome unknown: {{tool}}']


@pytest.mark.asyncio
async def test_questions_come_one_after_another(chat: Chat) -> None:
    await ask(chat)
    chat.socket.clear()
    second = {'title': 'Dentist 2', 'date': '2026-12-04'}
    # The answer is position 6; the intent 7 (seq 6), the result 8, the next question 9: `root:8`.
    chat.api.chat.turns.append([*effect(4, 6, data='Event added.'), request('c3', arguments=second), WAITING])
    await answer(chat, True)
    following = {**CARD, 'id': 'root:8', 'call': {'id': 'c3', 'name': 'my_cal_add_event', 'arguments': second}}
    assert questions(chat) == [None, following]
    assert chat.messages['chat', 'a1']['question'] == following
    assert statuses(chat, 'c3')[-1]['description'] == 'Waiting for your answer: {{tool}}'
    chat.socket.clear()
    chat.api.chat.turns.append([('model_output', {'content': 'Added one.'})])
    await answer(chat, False, question='root:8')
    assert answers(chat)[-1] == ('/v1/chat/threads/thr-1/inputs', {'answering': 'root:8', 'input': {'approve': False}})
    assert questions(chat) == [None]


@pytest.mark.asyncio
async def test_a_new_message_is_held_back_while_a_card_waits(chat: Chat) -> None:
    await ask(chat)
    posted = len(chat.mutations())
    chat.socket.clear()
    (error,) = await chat.turn('Something else', 'a2', 'a1')
    assert chat.status == 409
    assert error['error']['code'] == 'question_waiting'
    assert error['error']['message'] == 'Answer the question above first: allow the action or not.'
    # The agents host refused it: the thread holds no new input, and the card is shown again.
    assert [event['type'] for event in chat.api.chat.threads['thr-1']['events']][-1] == 'request'
    assert len(chat.mutations()) == posted + 1
    assert questions(chat) == [CARD]


@pytest.mark.asyncio
async def test_the_hold_reads_dutch(chat: Chat) -> None:
    await ask(chat)
    (error,) = await chat.turn('Iets anders', 'a2', 'a1', user_language='nl-NL')
    assert error['error']['message'] == 'Beantwoord eerst de vraag hierboven: sta de actie toe of niet.'


@pytest.mark.asyncio
async def test_an_answer_to_a_question_that_no_longer_waits_is_not_sent_and_ends_the_card(chat: Chat) -> None:
    await ask(chat)
    thread = chat.api.chat.threads['thr-1']
    thread.update(state='cancelled', pending=[])
    chat.socket.clear()
    status, body = await answer(chat, True)
    assert status == 409
    assert body['error']['code'] == 'question_closed'
    assert body['error']['question'] == 'ended'
    assert answers(chat) == []
    assert questions(chat) == [None]
    assert chat.messages['chat', 'a1']['question'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'refusal,code,question,message',
    [
        (
            (422, 'invalid_field', 'Sign in to Calendar to use its tools.', 'chat:tool_sources'),
            'invalid_field',
            'open',
            'Sign in to Calendar to use its tools. Connect under External connections in the + menu, '
            'then answer the question again.',
        ),
        (
            (409, 'changed', 'The turn ended.', 'chat:turn'),
            'changed',
            'ended',
            "This question ended because this chat's connections changed. Nothing was run. Send your message again.",
        ),
        (
            (401, 'credential_invalid', 'Credential invalid', None),
            'credential_invalid',
            'ended',
            'This question is no longer open. Nothing was run. Send your message again if you still want it.',
        ),
        (
            (404, 'not_found', 'Not found', None),
            'not_found',
            'open',
            'Your answer could not be sent. A connection of this chat may be unavailable; try again later.',
        ),
    ],
)
async def test_a_refused_answer_says_why_and_whether_the_question_stays(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, refusal: tuple, code: str, question: str, message: str
) -> None:
    await ask(chat)
    status_code, problem_code, detail, constraint = refusal
    handle = chat.api.chat.handle

    def refuse(request, body, owner):
        if body and 'answering' in body:
            return httpx_problem(status_code, problem_code, detail, constraint)
        return handle(request, body, owner)

    monkeypatch.setattr(chat.api.chat, 'handle', refuse)
    chat.socket.clear()
    status, body = await answer(chat, True)
    assert status == status_code
    assert body['error']['code'] == code
    assert body['error']['question'] == question
    assert body['error']['message'] == message
    stored = chat.messages['chat', 'a1']['question']
    assert (stored == CARD) is (question == 'open')
    assert questions(chat) == ([] if question == 'open' else [None])
    # A refused answer never stops the turn.
    assert [path for path, _ in chat.mutations() if path.endswith('/cancel')] == []


@pytest.mark.asyncio
async def test_a_stop_while_the_approved_call_runs_names_the_turns_opening_input(chat: Chat) -> None:
    await ask(chat)
    turn = agent_v2.AgentTurn(
        agent_v2.identity.build_client(), {'chat_id': 'chat', 'message_id': 'a1', 'user_id': 'alice'}, 'owui:user:alice'
    )
    assert await turn.waiting_on(QUESTION) == CARD
    # soev-api accepted the yes and the call is on its way.
    chat.api.chat.threads['thr-1']['state'] = 'running'
    turn.accept()
    await turn.cancel()
    # The opening input is position 2; the answer's input would not be the turn's.
    assert [(path, body) for path, body in chat.mutations() if path.endswith('/cancel')] == [
        ('/v1/chat/threads/thr-1/cancel', {'input': 2})
    ]


@pytest.mark.asyncio
async def test_a_new_message_in_a_thread_soev_api_shows_ended_stops_it_and_is_sent_again(chat: Chat) -> None:
    await ask(chat)
    handle = chat.api.chat.handle
    thread = chat.api.chat.threads['thr-1']

    def ended_by_soev_api(request, body, owner):
        # soev-api ended the waiting turn (decision 95): it shows `cancelled`, the agents host still waits.
        if request.method == 'GET' and request.url.path == '/v1/chat/threads/thr-1':
            response = handle(request, body, owner)
            view = json.loads(response.content)
            if view['status']['state'] == 'waiting':
                view['status'].update(state='cancelled', pending=[])
            return httpx_json(view)
        return handle(request, body, owner)

    monkeypatch_handle(chat, ended_by_soev_api)
    chunks = await chat.turn('Something else', 'a2', 'a1')
    assert content(chunks) == 'Answer: Something else'
    posted = [path for path, _ in chat.mutations()]
    assert posted[-3:] == [
        '/v1/chat/threads/thr-1/inputs',
        '/v1/chat/threads/thr-1/cancel',
        '/v1/chat/threads/thr-1/inputs',
    ]
    assert thread['events'][-1]['type'] == 'model_output'


@pytest.mark.asyncio
async def test_a_rebuilt_chat_shows_the_question_that_still_waits() -> None:
    from open_webui.soev import chat_presentation

    events = _thread_events()
    page = threads.ProjectionPage(
        thread_id='thr-1',
        generation='g1',
        title=None,
        messages=[
            {
                'position': 2,
                'content': {'role': 'user', 'text': 'Put the dentist in my calendar'},
                'finished': True,
                'version': None,
            },
            {
                'position': 3,
                'content': {'role': 'assistant', 'text': '', 'tool_calls': events[2]['payload']['tool_calls']},
                'finished': False,
                'version': None,
            },
            {'position': 4, 'content': {'role': 'tool', 'call_id': 'c1'}, 'finished': True, 'version': None},
        ],
        next_cursor=None,
    )
    status = {'state': 'waiting', 'pending': [events[4]], 'position': 5}
    shown = await chat_presentation.present_projection(page, events[:4], {'status': status, 'events': events})
    assistant = shown.messages[1].content
    assert assistant['question'] == CARD
    assert {line['call_id']: line['description'] for line in assistant['statusHistory']} == {
        'c1': 'Ran {{tool}}',
        'c2': 'Waiting for your answer: {{tool}}',
    }
    # A question the thread no longer waits on is not shown, and its call ran nothing.
    stopped = {'state': 'cancelled', 'pending': [], 'position': 6}
    ended = await chat_presentation.present_projection(page, events[:4], {'status': stopped, 'events': events})
    assert 'question' not in ended.messages[1].content
    assert {line['call_id']: line['description'] for line in ended.messages[1].content['statusHistory']}['c2'] == (
        'Stopped before {{tool}} ran'
    )


def test_what_became_of_each_asked_call_is_read_from_the_events() -> None:
    events = _thread_events()
    answered = [
        *events,
        _event('input', 6, {'payload': {'approve': True}}),
        _event('effect_intent', 7, {'kind': 'my_cal_add_event', 'args': ARGUMENTS, 'request_seq': 4}),
        _event('effect_result', 8, {'intent_seq': 6, 'data': None, 'error': 'Refused.', 'unknown': False}),
    ]
    finished = {'state': 'finished', 'pending': [], 'position': 8}
    assert tool_questions.outcomes(answered, finished)['c2'] == {
        'phase': 'failed',
        'name': 'my_cal_add_event',
        'arguments': ARGUMENTS,
        'error': 'Refused.',
    }
    declined = [*events, _event('input', 6, {'payload': {'approve': False}})]
    assert tool_questions.outcomes(declined, finished)['c2']['phase'] == 'declined'
    assert tool_questions.outcomes(events, {'state': 'waiting', 'pending': [events[4]]})['c2']['phase'] == 'waiting'
    assert tool_questions.opening_input(answered)['position'] == 2


def test_a_reload_reads_the_whole_thread_only_for_a_call_without_an_output() -> None:
    from open_webui.soev import chat_presentation

    events = _thread_events()
    # The question (position 5) may lie past the page's last message: the call it asks about has no output.
    assert chat_presentation.unanswered(events[:4])
    assert not chat_presentation.unanswered([*events[:4], _event('tool_output', 6, {'call_id': 'c2', 'elements': []})])


def _event(kind: str, position: int, payload: dict) -> dict:
    from open_webui.test.soev.fake_chat import frame

    return frame(kind, position, payload)


def _thread_events() -> list[dict]:
    return [
        _event('opened', 1, {'agent': 'test'}),
        _event('input', 2, {'payload': {'text': 'Put the dentist in my calendar', 'tool_sources': [GROUP]}}),
        *[_event(kind, position, payload) for position, (kind, payload) in enumerate(ASKING[:3], start=3)],
    ]


def httpx_problem(status: int, code: str, detail: str, constraint: str | None):
    import httpx

    body = {'status': status, 'code': code, 'detail': detail, **({'constraint': constraint} if constraint else {})}
    return httpx.Response(status, json=body, headers={'Content-Type': 'application/problem+json'})


def httpx_json(body: dict):
    import httpx

    return httpx.Response(200, json=body)


def monkeypatch_handle(chat: Chat, handle) -> None:
    chat.api.chat.handle = handle


@pytest.fixture
def answer_route(chat: Chat, monkeypatch: pytest.MonkeyPatch):
    """The answer route on its own app, for a signed-in alice whose chat `chat` holds message `a1`."""
    from types import SimpleNamespace

    import httpx
    from fastapi import FastAPI
    from httpx._client import AsyncClient  # The suite's fixture replaces `httpx.AsyncClient` with the fake relay.
    from open_webui.models.chats import Chats
    from open_webui.soev import question_routes
    from open_webui.utils.auth import get_verified_user

    app = FastAPI()
    app.include_router(question_routes.router, prefix='/api/v1/chats')
    app.dependency_overrides[get_verified_user] = lambda: SimpleNamespace(id='alice')
    owners = {'chat': 'alice', 'other': 'bob'}

    async def get_chat(chat_id: str):
        return SimpleNamespace(user_id=owners[chat_id]) if chat_id in owners else None

    monkeypatch.setattr(Chats, 'get_chat_by_id', get_chat)
    monkeypatch.setattr(question_routes, 'AGENT_API_ENABLED', True)
    started: list[dict] = []

    async def start(request, user, metadata, response, task_id):
        started.append({'metadata': metadata, 'task_id': task_id})
        async for _ in response.body_iterator:
            pass

    monkeypatch.setattr(question_routes, '_start', start)
    client = AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://owui.test')
    return SimpleNamespace(client=client, started=started)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'body',
    [
        {'answering': QUESTION, 'approve': True, 'model': 'llm'},
        {'answering': QUESTION, 'approve': 'true'},
        {'answering': QUESTION, 'approve': 1},
        {'answering': QUESTION},
        {'answering': 'root:4/../x', 'approve': True},
        {'approve': True},
    ],
)
async def test_the_answer_route_takes_only_a_question_id_and_a_yes_or_no(chat: Chat, answer_route, body) -> None:
    await ask(chat)
    response = await answer_route.client.post('/api/v1/chats/chat/messages/a1/answer', json=body)
    assert response.status_code == 422
    assert answers(chat) == []


@pytest.mark.asyncio
@pytest.mark.parametrize('chat_id,message_id', [('other', 'a1'), ('missing', 'a1'), ('chat', 'nowhere')])
async def test_only_the_chats_owner_answers_one_of_its_messages(
    chat: Chat, answer_route, chat_id: str, message_id: str
) -> None:
    await ask(chat)
    response = await answer_route.client.post(
        f'/api/v1/chats/{chat_id}/messages/{message_id}/answer', json={'answering': QUESTION, 'approve': True}
    )
    assert response.status_code == 404
    assert answers(chat) == []


@pytest.mark.asyncio
async def test_the_answer_route_streams_the_turn_on_as_a_chat_task(chat: Chat, answer_route) -> None:
    await ask(chat)
    chat.messages['chat', 'a1'].update(role='assistant', model='llm')
    chat.api.chat.turns.append([*effect(4, 6, data='Event added.'), ('model_output', {'content': 'Added it.'})])
    response = await answer_route.client.post(
        '/api/v1/chats/chat/messages/a1/answer',
        json={'answering': QUESTION, 'approve': True},
        headers={'Accept-Language': 'nl-NL'},
    )
    assert response.status_code == 200
    (started,) = answer_route.started
    assert response.json() == {'status': True, 'task_ids': [started['task_id']], 'chat_id': 'chat', 'message_id': 'a1'}
    assert started['metadata']['assistant_message_id'] == 'a1'
    assert started['metadata']['user_language'] == 'nl-NL'
    assert answers(chat) == [('/v1/chat/threads/thr-1/inputs', {'answering': QUESTION, 'input': {'approve': True}})]


@pytest.mark.asyncio
async def test_a_refused_answer_comes_back_from_the_route_with_its_reason(chat: Chat, answer_route) -> None:
    await ask(chat)
    chat.messages['chat', 'a1'].update(role='assistant')
    chat.api.chat.threads['thr-1'].update(state='finished', pending=[])
    response = await answer_route.client.post(
        '/api/v1/chats/chat/messages/a1/answer', json={'answering': QUESTION, 'approve': True}
    )
    assert response.status_code == 409
    assert response.json()['error']['question'] == 'ended'
    assert answer_route.started == []


@pytest.mark.asyncio
async def test_a_reload_shows_a_card_only_while_its_thread_still_waits(chat: Chat, monkeypatch) -> None:
    from open_webui.soev import question_routes

    from open_webui.models.chats import Chats

    monkeypatch.setattr(question_routes, 'AGENT_API_ENABLED', True)
    upsert = Chats.upsert_message_to_chat_by_id_and_message_id

    async def untouched(chat_id: str, message_id: str, updates: dict, *, touch: bool = True) -> None:
        # A card that went is no activity of the chat's.
        assert touch is False
        await upsert(chat_id, message_id, updates)

    await ask(chat)
    monkeypatch.setattr(Chats, 'upsert_message_to_chat_by_id_and_message_id', untouched)
    stored = copy.deepcopy(chat.messages['chat', 'a1'])
    history = {'history': {'messages': {'a1': stored}}}
    kept = await question_routes.refresh_questions('chat', copy.deepcopy(history), 'alice', owner_id='alice')
    assert kept['history']['messages']['a1']['question'] == CARD
    # Someone the chat is shared with sees no card: only the owner answers.
    shared = await question_routes.refresh_questions('chat', copy.deepcopy(history), 'bob', owner_id='alice')
    assert shared['history']['messages']['a1']['question'] is None
    assert chat.messages['chat', 'a1']['question'] == CARD
    # soev-api ended the waiting turn (decision 95): the card goes, and stays gone.
    chat.api.chat.threads['thr-1'].update(state='cancelled', pending=[])
    ended = await question_routes.refresh_questions('chat', copy.deepcopy(history), 'alice', owner_id='alice')
    assert ended['history']['messages']['a1']['question'] is None
    assert chat.messages['chat', 'a1']['question'] is None


@pytest.mark.asyncio
async def test_an_answer_to_a_question_that_was_replaced_shows_the_one_that_waits_now(chat: Chat) -> None:
    await ask(chat)
    # Answered yes from another tab: the call ran and the agent asked about the next one.
    second = {'title': 'Dentist 2', 'date': '2026-12-04'}
    chat.api.chat.turns.append([*effect(4, 6, data='Event added.'), request('c3', arguments=second), WAITING])
    await answer(chat, True)
    chat.socket.clear()
    status, body = await answer(chat, False)
    assert status == 409
    assert body['error']['question'] == 'ended'
    following = {**CARD, 'id': 'root:8', 'call': {'id': 'c3', 'name': 'my_cal_add_event', 'arguments': second}}
    assert questions(chat) == [following]
    assert chat.messages['chat', 'a1']['question'] == following
    assert answers(chat)[-1][1]['answering'] == QUESTION


def test_the_card_lists_the_calls_the_agent_asks_about_next() -> None:
    """One model output with a reading call and three writing ones: the first question's card names the two that
    follow, the second's the last, and a call to a tool outside the turn's servers is never listed."""
    tools = tool_questions.offered_tools({'tool_sources': [GROUP]})
    second, third = {'title': 'Dentist 2'}, {'title': 'Dentist 3'}
    calls = [
        {'id': 'c2', 'name': 'my_cal_add_event', 'arguments': ARGUMENTS},
        {'id': 'c1', 'name': 'my_cal_list_events', 'arguments': {}},
        {'id': 'c3', 'name': 'my_cal_add_event', 'arguments': second},
        {'id': 'c9', 'name': 'search_web', 'arguments': {}},
        {'id': 'c4', 'name': 'my_cal_add_event', 'arguments': third},
    ]
    events = [
        {
            'type': 'model_output',
            'stream': 'root',
            'payload': {'tool_calls': [{'id': 'c0', 'name': 'my_cal_add_event'}]},
        },
        {'type': 'model_output', 'stream': 'sub', 'payload': {'tool_calls': []}},
        {'type': 'model_output', 'stream': 'root', 'payload': {'tool_calls': calls}},
    ]
    assert tool_questions.output_calls(events) == calls
    name, payload = request()
    frame = {'id': QUESTION, 'type': name, 'payload': payload}
    status = {'state': 'waiting', 'pending': [frame]}
    also = tool_questions.waiting_card(status, tools, calls)['also']
    assert [(each['call']['id'], each['call']['arguments'], each['tool']) for each in also] == [
        ('c3', second, 'add-event'),
        ('c4', third, 'add-event'),
    ]
    assert also[0]['server'] == 'my_cal' and also[0]['source'] == SERVER
    name, payload = request('c3', arguments=second)
    later = tool_questions.card({'id': 'root:8', 'type': name, 'payload': payload}, tools, calls)
    assert [each['call']['id'] for each in later['also']] == ['c4']
    # Without the model output's calls, or for a call it does not list, the card stands alone.
    assert tool_questions.waiting_card(status, tools)['also'] == []
    assert tool_questions.card(frame, tools, calls[2:])['also'] == []
