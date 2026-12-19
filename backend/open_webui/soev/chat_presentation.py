"""Attach OWUI presentation data without changing the platform's message cursors."""

from open_webui.soev import model_catalog, sandbox_files, tool_questions
from open_webui.soev.threads import ProjectionPage
from open_webui.utils.agent_v2 import AgentTurn


# [Claude] The events that answer a tool call: its output, or a `found` that answers a tool search or a refused call to
# a hidden tool (GRA-1006).
_ANSWERS = frozenset({'tool_output', 'found'})


def _objects(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def needs_sources(page: ProjectionPage) -> bool:
    for message in page.messages:
        content = message.content
        if not isinstance(content, dict) or content.get('role') != 'assistant':
            continue
        cited = {
            citation['written']
            for marker in _objects(content.get('markers'))
            for citation in _objects(marker.get('cited'))
            if isinstance(citation.get('source'), str) and isinstance(citation.get('written'), int)
        }
        supplied = {source['n'] for source in _objects(content.get('sources')) if isinstance(source.get('n'), int)}
        if cited - supplied:
            return True
    return False


def needs_events(page: ProjectionPage) -> bool:
    if needs_sources(page):
        return True
    for message in page.messages:
        content = message.content
        if not isinstance(content, dict) or content.get('role') != 'assistant':
            continue
        calls = {
            call['id']
            for call in _objects(content.get('tool_calls'))
            if isinstance(call.get('id'), str) and isinstance(call.get('name'), str)
        }
        statuses = {
            status['call_id']
            for status in _objects(content.get('statusHistory'))
            if isinstance(status.get('call_id'), str) and status.get('done')
        }
        if calls - statuses:
            return True
    return False


def unanswered(events: list[dict]) -> bool:
    """[Claude] Whether a call the model made has no output among the events read: it may be one the agent asked
    about (GRA-892), whose outcome only the thread as a whole tells."""
    answered = {
        event['payload'].get('call_id')
        for event in events
        if event.get('type') in _ANSWERS and isinstance(event.get('payload'), dict)
    }
    return any(
        isinstance(call.get('id'), str) and call['id'] not in answered
        for event in events
        if event.get('type') == 'model_output' and event.get('stream') == 'root'
        for call in _objects((event.get('payload') or {}).get('tool_calls'))
    )


async def present_projection(page: ProjectionPage, events: list[dict], thread: dict | None = None) -> ProjectionPage:
    """[Claude] `thread` is the thread as read whole (its `status` and every event), when the page has a call without
    an answer: a call the agent asked about is shown as what became of it, and the question the thread still waits on
    as a card (`question`) on the newest assistant message (GRA-892)."""
    turn = AgentTurn(None, {}, '')
    asked, card = _asked(thread)
    boundary = max((message.position for message in page.messages), default=0)
    events = [event for event in events if event.get('stream') == 'root' and event['position'] <= boundary]
    await turn._seed_sources(events, boundary)
    requested, models = None, {}
    for event in sorted(events, key=lambda event: event['position']):
        payload = event.get('payload') or {}
        if event['type'] == 'input':
            requested = payload.get('model')
        if event['type'] == 'model_output' and isinstance(payload.get('model'), str):
            models[event['position']] = model_catalog.catalog_id(
                payload.get('answered_model') or payload['model'],
                requested=None if payload.get('answered_model') else requested,
            )
    outputs = {
        event['payload']['call_id']: event['payload']
        for event in events
        if event['type'] == 'tool_output' and event['payload'].get('call_id')
    }
    found = {
        event['payload']['call_id']: event['payload']
        for event in events
        if event['type'] == 'found' and event['payload'].get('call_id')
    }
    calls = {
        call['id']: call
        for event in events
        if event['type'] == 'model_output'
        for call in _objects(event['payload'].get('tool_calls'))
        if isinstance(call.get('id'), str)
    }
    messages = []
    newest = max(
        (
            message.position
            for message in page.messages
            if isinstance(message.content, dict) and message.content.get('role') == 'assistant'
        ),
        default=None,
    )
    after = (
        any(
            isinstance(message.content, dict) and message.content.get('role') == 'user' and message.position > newest
            for message in page.messages
        )
        if newest is not None
        else True
    )
    for message in page.messages:
        content = message.content
        if not isinstance(content, dict) or content.get('role') != 'assistant':
            messages.append(message)
            continue
        content = dict(content)
        if isinstance(content.get('model'), str):
            content['model'] = models.get(message.position) or model_catalog.catalog_id(content['model'])
        if sources := _sources(content, turn):
            content['sources'] = sources
        if statuses := _statuses(content, turn, calls, outputs, message.finished, asked, found):
            content['statusHistory'] = statuses
        if files := _delivered(content, outputs, page.thread_id):
            content['files'] = [*_objects(content.get('files')), *files]
        if card is not None and not after and message.position == newest:
            content['question'] = card
        messages.append(message.model_copy(update={'content': content}))
    return page.model_copy(update={'messages': messages})


def _sources(content: dict, turn: AgentTurn) -> list[dict]:
    sources = _objects(content.get('sources'))
    for marker in _objects(content.get('markers')):
        for citation in _objects(marker.get('cited')):
            if not isinstance(citation.get('source'), str):
                continue
            source = turn.citations.sources.get(citation.get('source'))
            if source is None:
                source = next(
                    (s for s in turn.citations.sources.values() if s['source']['id'] == citation.get('source')),
                    None,
                )
            if source is not None and isinstance(citation.get('written'), int):
                numbered = {**source, 'n': citation['written']}
                if numbered not in sources:
                    sources.append(numbered)
    return sources


def _asked(thread: dict | None) -> tuple[dict, dict | None]:
    """[Claude] What became of each call the agent asked about, and the card of the question the thread waits on."""
    if not isinstance(thread, dict):
        return {}, None
    events = [event for event in _objects(thread.get('events')) if event.get('stream') == 'root']
    status = thread.get('status')
    opening = tool_questions.opening_input(events)
    offered = tool_questions.offered_tools(((opening or {}).get('payload') or {}).get('payload'))
    card = tool_questions.waiting_card(status, offered, tool_questions.output_calls(events))
    return tool_questions.outcomes(events, status), card


def _statuses(
    content: dict,
    turn: AgentTurn,
    calls: dict,
    outputs: dict,
    finished: bool,
    asked: dict | None = None,
    found: dict | None = None,
) -> list[dict]:
    statuses = _objects(content.get('statusHistory'))
    for call in _objects(content.get('tool_calls')):
        if not isinstance(call.get('id'), str) or not isinstance(call.get('name'), str):
            continue
        call = calls.get(call['id'], call)
        shown = next((index for index, existing in enumerate(statuses) if existing.get('call_id') == call['id']), None)
        if (outcome := (asked or {}).get(call['id'])) is not None:
            # [Claude] A call asked about has no tool output: its line says what became of it, over any other.
            status = turn.asked_line(call['name'], call.get('arguments') or {}, outcome['phase'])
            line = {**status, 'call_id': call['id'], 'done': outcome['phase'] != 'running'}
            if shown is None:
                statuses.append(line)
            else:
                statuses[shown] = line
            continue
        if (loaded := (found or {}).get(call['id'])) is not None:
            # [Claude] A tool search, or a refused call to a hidden tool, is answered by a `found` (GRA-1006).
            status, done = turn.found_status(call['name'], call.get('arguments') or {}, loaded), True
        else:
            output = outputs.get(call['id'], {} if call['id'] not in calls and finished else None)
            status, done = turn.tool_status(call['name'], call.get('arguments') or {}, output), output is not None
        if shown is None:
            statuses.append({**status, 'call_id': call['id'], 'done': done})
    return statuses


def _delivered(content: dict, outputs: dict, thread_id: str) -> list[dict]:
    """[Gradient] The files the sandbox delivered in this message's tool calls, as the live turn attached them."""
    files = []
    for call in _objects(content.get('tool_calls')):
        output = outputs.get(call.get('id')) if isinstance(call.get('id'), str) else None
        if output is not None:
            files += sandbox_files.delivered_files(output.get('elements') or [], thread_id)
    return files
