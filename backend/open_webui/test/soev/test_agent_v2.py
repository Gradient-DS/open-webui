"""Exercise v2 routing and branching against the authenticated fake relay."""

import asyncio
import base64
import copy
import hashlib
import html
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from open_webui.models.chat_messages import ChatMessages
from open_webui.models.chats import ChatForm, Chats
from open_webui.socket import main as socket_main
from open_webui.soev import acting, agent_threads, identity, ingest, sandbox_files, threads
from open_webui.soev.client import ChatEvent, SoevApiError, SoevClient
from open_webui.test.soev.fake_api import FakeSoevApi, person_ref
from open_webui.utils import agent, agent_v2
from opentelemetry import trace
from starlette.responses import JSONResponse, StreamingResponse

# The turn's tools field while the web search control is Uit (or absent).
WEB_SEARCH_OFF = {
    'web_search': 'off',
    'fetch': 'off',
    'search_live_documents': 'off',
    'list_live_folder': 'off',
    'attach_live_document': 'off',
    'search_mail': 'off',
    'read_mail': 'off',
}


async def render(turn: agent_v2.AgentTurn, event: ChatEvent) -> list[dict]:
    """Render one event as the stream does: its chunks, then the anchors of the calls it started."""
    return await turn.render(event) + await turn.start_pending_tools()


@dataclass
class Chat:
    api: FakeSoevApi
    messages: dict[tuple[str, str], dict] = field(default_factory=dict)
    socket: list[dict] = field(default_factory=list)
    # The HTTP status of the last turn refused before its stream.
    status: int | None = None

    async def response(
        self,
        text: Any,
        message_id: str,
        parent: str | None = None,
        *,
        chat_id: str = 'chat',
        stream: bool = True,
        form_data: dict[str, Any] | None = None,
        **metadata: Any,
    ) -> StreamingResponse | JSONResponse | dict:
        async with asyncio.timeout(8):
            return await agent.call_agent_api(
                None,
                {
                    'model': 'custom',
                    'stream': stream,
                    'messages': [
                        {'role': 'system', 'content': 'HISTORY MUST NOT LEAVE'},
                        {'role': 'user', 'content': 'wrong input'},
                    ],
                    **(form_data or {}),
                },
                {
                    'chat_id': chat_id,
                    'message_id': message_id,
                    'user_message_id': 'user-' + message_id,
                    'user_message': {'id': 'user-' + message_id, 'content': text},
                    'parent_message_id': parent,
                    'user_id': 'alice',
                    'model': {'info': {'base_model_id': 'llm'}},
                    **metadata,
                },
            )

    async def turn(self, text: Any, message_id: str, parent: str | None = None, **kwargs: Any) -> list[dict]:
        """The streamed chunks, or the one error a turn refused before its stream answered with."""
        response = await self.response(text, message_id, parent, **kwargs)
        if isinstance(response, JSONResponse):
            self.status = response.status_code
            assert self.status >= 400
            return [json.loads(response.body)]
        assert isinstance(response, StreamingResponse)
        async with asyncio.timeout(8):
            raw = ''.join([part async for part in response.body_iterator])
        assert raw.endswith('data: [DONE]\n\n')
        return [
            json.loads(line[6:]) for line in raw.splitlines() if line.startswith('data: ') and line != 'data: [DONE]'
        ]

    def bookmark(self, message_id: str, chat_id: str = 'chat') -> dict:
        return self.messages[chat_id, message_id]['meta']['agent_v2']

    def mutations(self) -> list[tuple[str, dict | None]]:
        return [
            (request.url.path, json.loads(request.content) if request.content else None)
            for request in self.api.chat.requests
            if request.method == 'POST'
        ]


@pytest.fixture
def chat(chat_http: FakeSoevApi, monkeypatch: pytest.MonkeyPatch, platform_capabilities) -> Chat:
    result = Chat(chat_http)

    async def get(chat_id: str, message_id: str) -> dict | None:
        return copy.deepcopy(result.messages.get((chat_id, message_id)))

    async def upsert(chat_id: str, message_id: str, updates: dict) -> None:
        result.messages.setdefault((chat_id, message_id), {}).update(copy.deepcopy(updates))

    async def emit(event: dict) -> None:
        result.socket.append(copy.deepcopy(event))

    monkeypatch.setattr(Chats, 'get_message_by_id_and_message_id', get)
    monkeypatch.setattr(Chats, 'upsert_message_to_chat_by_id_and_message_id', upsert)
    monkeypatch.setattr(agent, 'Config', SimpleNamespace(get=AsyncMock(return_value='test')))
    monkeypatch.setattr(agent_v2, 'get_event_emitter', AsyncMock(return_value=emit))
    monkeypatch.setattr(agent_v2, '_web_search_allowed', AsyncMock(return_value=True))
    monkeypatch.setattr(agent_v2, '_documents_allowed', AsyncMock(return_value=True))
    # [Gradient] Let this suite exercise the attached-text/page contract without changing the shared relay fake.
    refusal = result.api.chat._refusal

    def with_attachments(body: dict, *, opening: bool) -> httpx.Response | None:
        turn = body.get('input')
        if isinstance(turn, dict):
            body = {**body, 'input': {key: value for key, value in turn.items() if key not in ('texts', 'urls')}}
        return refusal(body, opening=opening)

    monkeypatch.setattr(result.api.chat, '_refusal', with_attachments)
    return result


def content(chunks: list[dict], key: str = 'content') -> str:
    return ''.join(chunk['choices'][0]['delta'].get(key, '') for chunk in chunks if chunk.get('choices'))


@pytest.mark.asyncio
async def test_third_turn_sends_only_the_new_input(chat: Chat) -> None:
    for index in range(1, 4):
        await chat.turn(f'turn {index}', f'a{index}', f'a{index - 1}' if index > 1 else None)
    assert chat.mutations() == [
        (
            '/v1/chat/threads',
            {
                'input': {'text': 'turn 1', 'knowledge': [], 'documents': 'off', 'tools': WEB_SEARCH_OFF},
                'agent': 'test',
                'model': 'llm',
            },
        ),
        (
            '/v1/chat/threads/thr-1/inputs',
            {'input': {'text': 'turn 2', 'knowledge': [], 'documents': 'off', 'tools': WEB_SEARCH_OFF}, 'model': 'llm'},
        ),
        (
            '/v1/chat/threads/thr-1/inputs',
            {'input': {'text': 'turn 3', 'knowledge': [], 'documents': 'off', 'tools': WEB_SEARCH_OFF}, 'model': 'llm'},
        ),
    ]
    assert [chat.bookmark(f'a{i}') for i in range(1, 4)] == [
        {'thread_id': 'thr-1', 'position': position} for position in (3, 5, 7)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'operation,parent,text,at',
    [
        ('regenerate', 'a2', 'third', 5),
        ('edit', 'a1', 'edited second', 3),
        ('copy', 'a1', 'copied second', 3),
        ('switch', 'a2', 'other third', 5),
    ],
)
async def test_branch_rule_covers_regenerate_edit_copy_and_switch(
    chat: Chat, operation: str, parent: str, text: str, at: int
) -> None:
    await chat.turn('first', 'a1')
    await chat.turn('second', 'a2', 'a1')
    await chat.turn('third', 'a3', 'a2')
    chat_id = 'copy' if operation == 'copy' else 'chat'
    if operation == 'copy':
        chat.messages[chat_id, parent] = copy.deepcopy(chat.messages['chat', parent])
    original = copy.deepcopy(chat.api.chat.threads['thr-1']['events'])
    await chat.turn(text, 'new-answer', parent, chat_id=chat_id)
    assert chat.mutations()[-2:] == [
        ('/v1/chat/threads/thr-1/fork', {'at': at}),
        (
            '/v1/chat/threads/thr-2/inputs',
            {'input': {'text': text, 'knowledge': [], 'documents': 'off', 'tools': WEB_SEARCH_OFF}, 'model': 'llm'},
        ),
    ]
    assert chat.api.chat.threads['thr-1']['events'] == original
    assert chat.bookmark('new-answer', chat_id) == {'thread_id': 'thr-2', 'position': at + 2}
    inputs = [
        event['payload']['payload']['text']
        for event in chat.api.chat.threads['thr-2']['events']
        if event['type'] == 'input'
    ]
    assert inputs == (['first', 'second', text] if at == 5 else ['first', text])


@pytest.mark.asyncio
async def test_copy_at_head_uses_inputs_and_original_then_forks(chat: Chat) -> None:
    await chat.turn('first', 'a1')
    chat.messages['copy', 'a1'] = copy.deepcopy(chat.messages['chat', 'a1'])
    await chat.turn('copy continuation', 'a2', 'a1', chat_id='copy')
    assert chat.mutations()[-1][0] == '/v1/chat/threads/thr-1/inputs'
    await chat.turn('original continuation', 'a2', 'a1')
    assert chat.mutations()[-2] == ('/v1/chat/threads/thr-1/fork', {'at': 3})


@pytest.mark.asyncio
async def test_first_turn_regenerate_opens_another_thread(chat: Chat) -> None:
    await chat.turn('first', 'a1')
    await chat.turn('first', 'regenerated')
    assert [path for path, _ in chat.mutations()] == ['/v1/chat/threads', '/v1/chat/threads']
    assert chat.bookmark('regenerated')['thread_id'] == 'thr-2'


def seed_collection(api: FakeSoevApi, key: str, name: str, description: str | None = None) -> None:
    api.collections[key] = {
        'key': key,
        'name': name,
        'description': description,
        'visibility': 'public',
        'principals': [],
        'writers': [],
        'created_at': api.now,
        'updated_at': api.now,
    }


@pytest.mark.asyncio
async def test_one_text_input_and_the_selected_knowledge_by_its_current_name(chat: Chat) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten', 'Getekende contracten')
    seed_collection(chat.api, 'kb-b', 'Notulen')
    await chat.turn(
        [
            {'type': 'text', 'text': 'one'},
            {'type': 'image_url', 'image_url': {'url': 'private image'}},
            {'type': 'text', 'text': 'two'},
        ],
        'a1',
        files=[{'type': 'collection', 'id': 'kb-a', 'name': 'Name when picked'}],
        knowledge=[{'id': 'kb-a'}, {'id': 'kb-b'}],
    )
    assert chat.mutations()[0][1] == {
        'input': {
            'text': 'one\ntwo',
            'knowledge': [
                {'key': 'kb-a', 'name': 'Contracten', 'description': 'Getekende contracten'},
                {'key': 'kb-b', 'name': 'Notulen'},
            ],
            'documents': 'off',
            'tools': WEB_SEARCH_OFF,
        },
        'agent': 'test',
        'model': 'llm',
    }


@pytest.mark.asyncio
async def test_a_models_files_notes_and_legacy_entries_are_not_knowledge(chat: Chat) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten')
    await chat.turn(
        'question',
        'a1',
        knowledge=[
            {'id': 'kb-a', 'type': 'collection'},
            {'id': 'file-1', 'type': 'file'},
            {'id': 'note-1', 'type': 'note'},
            {'collection_name': 'legacy-chroma'},
        ],
    )
    assert chat.mutations()[-1][1]['input']['knowledge'] == [{'key': 'kb-a', 'name': 'Contracten'}]


def seed_hidden_collection(api: FakeSoevApi, key: str, name: str) -> None:
    """A knowledge base that exists, readable by OWUI's service principal but not by the user."""
    seed_collection(api, key, name)
    api.collections[key].update(visibility='restricted', principals=['owui:service:webui'])


def notices(chat: Chat) -> list[dict]:
    """The turn's notices events: the lines above the answer and the chat entries dropped."""
    return [event['data'] for event in chat.socket if event['type'] == 'chat:message:notices']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected',
    [
        (
            'nl-NL',
            [
                '2 kennisbanken in deze chat zijn niet toegankelijk en zijn overgeslagen.',
                "Kennisbank 'Oud' bestaat niet meer en is uit deze chat gehaald.",
            ],
        ),
        (
            'en-US',
            [
                '2 knowledge bases in this chat are not accessible and were skipped.',
                "Knowledge base 'Oud' no longer exists and was removed from this chat.",
            ],
        ),
    ],
)
async def test_unavailable_knowledge_is_left_out_with_a_notice_naming_only_the_deleted(
    chat: Chat, language: str, expected: list[str]
) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten')
    for key in ('kb-secret', 'kb-private'):
        seed_hidden_collection(chat.api, key, 'Vertrouwelijk dossier')
    chunks = await chat.turn(
        'next',
        'a1',
        files=[
            {'type': 'collection', 'id': 'kb-a'},
            {'type': 'collection', 'id': 'kb-secret', 'name': 'Vertrouwelijk dossier'},
            {'type': 'collection', 'id': 'kb-private', 'name': 'Vertrouwelijk dossier'},
            {'type': 'collection', 'id': 'kb-gone', 'name': 'Oud'},
        ],
        user_language=language,
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert sent['knowledge'] == [{'key': 'kb-a', 'name': 'Contracten'}]
    assert sent['text'] == 'next\n\nAttachment status:\n3 selected knowledge bases not available, left out'
    assert notices(chat) == [{'notices': expected, 'removed': ['kb-gone']}]
    assert chat.messages['chat', 'a1']['notices'] == expected
    assert not any('Vertrouwelijk dossier' in line or 'kb-' in line for line in expected)


@pytest.mark.asyncio
async def test_an_assistants_own_unavailable_knowledge_is_counted_and_stays(chat: Chat) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten')
    seed_hidden_collection(chat.api, 'kb-secret', 'Geheim')
    await chat.turn('next', 'a1', knowledge=[{'id': 'kb-a'}, {'id': 'kb-secret'}, {'id': 'kb-gone'}])
    assert chat.mutations()[-1][1]['input']['knowledge'] == [{'key': 'kb-a', 'name': 'Contracten'}]
    assert notices(chat) == [
        {
            'notices': [
                '1 knowledge base of this assistant is not accessible and was skipped.',
                '1 knowledge base of this assistant no longer exists and was skipped.',
            ],
            'removed': [],
        }
    ]


@pytest.mark.asyncio
async def test_a_deleted_item_is_dropped_from_the_chats_selection(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    selection = [
        {'type': 'collection', 'id': 'kb-gone', 'name': 'Oud'},
        {'type': 'collection', 'id': 'kb-secret', 'name': 'Geheim'},
        {'type': 'file', 'id': 'kept'},
    ]
    stored = SimpleNamespace(chat={'files': selection})
    monkeypatch.setattr(Chats, 'get_chat_by_id', AsyncMock(return_value=stored))
    monkeypatch.setattr(Chats, 'update_chat_by_id', AsyncMock())
    seed_hidden_collection(chat.api, 'kb-secret', 'Geheim')
    await chat.turn('next', 'a1', files=selection[:2])
    Chats.update_chat_by_id.assert_awaited_once_with('chat', {'files': selection[1:]}, touch=False)


@pytest.mark.asyncio
async def test_a_temporary_chat_only_shows_its_notices(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket_main, 'SESSION_POOL', {'sid-1': {}})
    monkeypatch.setattr(socket_main, 'TEMPORARY_AGENT_THREADS', {})
    monkeypatch.setattr(Chats, 'update_chat_by_id', AsyncMock())
    await chat.turn('next', 'a1', files=[{'type': 'collection', 'id': 'kb-gone'}], chat_id='temporary:sid-1:chat')
    Chats.update_chat_by_id.assert_not_awaited()
    assert not chat.messages
    assert notices(chat)[0]['removed'] == ['kb-gone']


@pytest.mark.asyncio
async def test_a_turn_without_unavailable_items_shows_no_notice(chat: Chat) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten')
    await chat.turn('next', 'a1', files=[{'type': 'collection', 'id': 'kb-a'}])
    assert notices(chat) == []
    assert 'notices' not in chat.messages['chat', 'a1']


def stored_files(chat: Chat, monkeypatch: pytest.MonkeyPatch, **statuses: str | None) -> None:
    """File records by id, owned by alice, each with its processing status."""
    records = {
        file_id: SimpleNamespace(id=file_id, user_id='alice', filename=f'{file_id}.pdf', meta={'status': status})
        for file_id, status in statuses.items()
    }
    for record in records.values():
        key = (record.meta or {}).get('collection_name') or ingest.attachments_collection_key(record.user_id)
        if key.startswith('file-'):
            continue
        if key not in chat.api.collections:
            seed_collection(chat.api, key, 'Chat attachments')
        chat.api.add_document(key, record.id)
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', AsyncMock(side_effect=records.get))


@pytest.mark.asyncio
async def test_attached_files_are_sent_with_their_collection_and_name(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored_files(chat, monkeypatch, f1='completed', f2='completed', f3=None)
    await chat.turn(
        'question',
        'a1',
        files=[
            {'type': 'file', 'id': 'f1', 'name': 'rapport.pdf', 'collection_name': 'owui-attachments-alice'},
            {'type': 'file', 'id': 'f2', 'name': 'besluit.docx', 'collection_name': ''},
            {'type': 'file', 'id': 'f3', 'name': 'oud.txt'},
            {'type': 'file', 'id': 'f1', 'name': 'rapport.pdf', 'collection_name': 'owui-attachments-alice'},
        ],
    )
    attachments_key = ingest.attachments_collection_key('alice')
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': 'owui-attachments-alice', 'file_id': 'f1', 'name': 'rapport.pdf'},
        {'collection_key': attachments_key, 'file_id': 'f2', 'name': 'besluit.docx'},
        {'collection_key': attachments_key, 'file_id': 'f3', 'name': 'oud.txt'},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('requester', [None, 'owui:user:alice'])
@pytest.mark.parametrize('collection_exists', [False, True])
async def test_unreadable_chat_attachments_are_skipped_with_a_notice_and_the_turn_continues(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, requester, collection_exists
) -> None:
    from contextvars import ContextVar

    from open_webui.soev import acting

    stored_files(chat, monkeypatch, f1='completed')
    key = ingest.attachments_collection_key('alice')
    if collection_exists:
        chat.api.collections[key].update(
            personal=True,
            created_by=person_ref('alice'),
            visibility='restricted',
            principals=['owui:service:webui'],
            writers=[],
        )
    else:
        del chat.api.collections[key]
    monkeypatch.setattr(acting, '_requester_ref', ContextVar('test-requester', default=requester))
    chunks = await chat.turn('Please answer anyway', 'a1', files=[{'type': 'file', 'id': 'f1', 'name': 'Report.pdf'}])
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert 'attachments' not in sent
    assert 'Report.pdf' in sent['text']
    assert notices(chat) == [{'notices': ["File 'Report.pdf' is not accessible and was skipped."], 'removed': []}]


@pytest.mark.asyncio
async def test_the_file_record_names_the_collection_and_a_chat_entry_never_does(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A v1 entry's `file-<id>` is not a soev-api collection; a migrated upload's record names its collection."""
    records = {
        'v1': SimpleNamespace(id='v1', user_id='alice', filename='oud.pdf', meta={'status': 'completed'}),
        'moved': SimpleNamespace(
            id='moved',
            user_id='bob',
            filename='gedeeld.pdf',
            meta={'status': 'completed', 'collection_name': ingest.attachments_collection_key('bob')},
        ),
    }
    for record in records.values():
        key = (record.meta or {}).get('collection_name') or ingest.attachments_collection_key(record.user_id)
        if key.startswith('file-'):
            continue
        if key not in chat.api.collections:
            seed_collection(chat.api, key, 'Chat attachments')
        chat.api.add_document(key, record.id)
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', AsyncMock(side_effect=records.get))
    await chat.turn(
        'question',
        'a1',
        files=[
            {'type': 'file', 'id': 'v1', 'name': 'oud.pdf', 'collection_name': 'file-v1'},
            {'type': 'file', 'id': 'moved', 'name': 'gedeeld.pdf', 'collection_name': 'file-moved'},
        ],
    )
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': ingest.attachments_collection_key('alice'), 'file_id': 'v1', 'name': 'oud.pdf'},
        {'collection_key': ingest.attachments_collection_key('bob'), 'file_id': 'moved', 'name': 'gedeeld.pdf'},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected',
    [
        (
            'en-US',
            "File 'oud.pdf' was uploaded before an update and cannot be read. Upload the file again.",
        ),
        (
            'nl-NL',
            "Bestand 'oud.pdf' is vóór een update geüpload en kan niet worden gelezen. Upload het bestand opnieuw.",
        ),
    ],
)
async def test_an_upload_the_v2_migration_left_in_its_v1_collection_is_left_out_with_a_notice(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, language: str, expected: str
) -> None:
    """Its record still names the v1 per-file collection `file-<id>`, which soev-api does not have."""
    records = {
        'old': SimpleNamespace(
            id='old', user_id='alice', filename='oud.pdf', meta={'status': 'completed', 'collection_name': 'file-old'}
        ),
        'ok': SimpleNamespace(id='ok', user_id='alice', filename='goed.pdf', meta={'status': 'completed'}),
    }
    for record in records.values():
        key = (record.meta or {}).get('collection_name') or ingest.attachments_collection_key(record.user_id)
        if key.startswith('file-'):
            continue
        if key not in chat.api.collections:
            seed_collection(chat.api, key, 'Chat attachments')
        chat.api.add_document(key, record.id)
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', AsyncMock(side_effect=records.get))
    files = [{'type': 'file', 'id': 'old', 'name': 'oud.pdf'}, {'type': 'file', 'id': 'ok', 'name': 'goed.pdf'}]
    chunks = await chat.turn('question', 'a1', files=files, user_language=language)
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert [item['file_id'] for item in sent['attachments']] == ['ok']
    assert sent['text'] == 'question\n\nAttachment status:\nnot available, left out: oud.pdf'
    assert notices(chat) == [{'notices': [expected], 'removed': []}]


@pytest.mark.asyncio
async def test_a_file_picked_from_a_knowledge_base_is_sent_as_that_kb_document(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_collection(chat.api, 'kb-cloud', 'OneDrive')
    seed_collection(chat.api, 'kb-local', 'Contracten')
    chat.api.add_document('kb-cloud', 'onedrive-item-1', filename='factuur-0042.pdf', schedule_ids=['sch-1'])
    chat.api.add_document('kb-local', 'f-local', filename='contract.pdf')
    # The synced document has no OWUI File row; the local one keeps its upload's row, without a collection.
    stored_files(chat, monkeypatch, **{'f-local': 'completed'})
    chunks = await chat.turn(
        'question',
        'a1',
        files=[
            {'type': 'file', 'id': 'onedrive-item-1', 'name': 'factuur-0042.pdf', 'knowledge_id': 'kb-cloud'},
            {'type': 'file', 'id': 'f-local', 'name': 'contract.pdf', 'knowledge_id': 'kb-local'},
        ],
    )
    assert not any('error' in chunk for chunk in chunks)
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': 'kb-cloud', 'file_id': 'onedrive-item-1', 'name': 'factuur-0042.pdf'},
        {'collection_key': 'kb-local', 'file_id': 'f-local', 'name': 'contract.pdf'},
    ]


@pytest.mark.asyncio
async def test_a_knowledge_base_file_the_user_cannot_read_there_is_left_out_with_a_notice(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten')
    seed_hidden_collection(chat.api, 'kb-secret', 'Geheim')
    chat.api.add_document('kb-a', 'elsewhere', filename='elders.pdf')
    chat.api.add_document('kb-a', 'ok', filename='goed.pdf')
    chat.api.add_document('kb-secret', 'hidden', filename='verborgen.pdf')
    stored_files(chat, monkeypatch, busy='processing')
    chunks = await chat.turn(
        'question',
        'a1',
        files=[
            {'type': 'file', 'id': 'ok', 'name': 'goed.pdf', 'knowledge_id': 'kb-a'},
            {'type': 'file', 'id': 'removed', 'name': 'weg.pdf', 'knowledge_id': 'kb-a'},
            {'type': 'file', 'id': 'elsewhere', 'name': 'elders.pdf', 'knowledge_id': 'kb-gone'},
            {'type': 'file', 'id': 'busy', 'name': 'bezig.pdf', 'knowledge_id': 'kb-a'},
            {'type': 'file', 'id': 'hidden', 'name': 'verborgen.pdf', 'knowledge_id': 'kb-secret'},
        ],
        user_language='nl-NL',
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert sent['attachments'] == [{'collection_key': 'kb-a', 'file_id': 'ok', 'name': 'goed.pdf'}]
    assert notices(chat) == [
        {
            'notices': [
                "Bestand 'weg.pdf' bestaat niet meer en is uit deze chat gehaald.",
                "Bestand 'elders.pdf' bestaat niet meer en is uit deze chat gehaald.",
                "Bestand 'bezig.pdf' wordt nog verwerkt en is deze keer overgeslagen.",
                "Bestand 'verborgen.pdf' is niet toegankelijk en is overgeslagen.",
            ],
            'removed': ['removed', 'elsewhere'],
        }
    ]
    assert sent['text'].splitlines()[2:] == [
        'Attachment status:',
        'still processing: bezig.pdf',
        'not available, left out: weg.pdf',
        'not available, left out: elders.pdf',
        'not available, left out: verborgen.pdf',
    ]


@pytest.mark.asyncio
async def test_attached_images_are_not_attachments(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    stored_files(chat, monkeypatch, img='completed')
    await chat.turn('question', 'a1', files=[{'type': 'file', 'id': 'img', 'content_type': 'image/png'}])
    assert 'attachments' not in chat.mutations()[-1][1]['input']
    assert 'images' not in chat.mutations()[-1][1]['input']


@pytest.mark.asyncio
@pytest.mark.parametrize('allowed', [True, False])
@pytest.mark.parametrize('enabled', [True, False])
async def test_attached_urls_are_filtered_and_sent_even_without_web_search(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, allowed: bool, enabled: bool
) -> None:
    monkeypatch.setattr(agent_v2, '_web_search_allowed', AsyncMock(return_value=allowed))
    longest = 'https://example.org/' + 'a' * 1980
    assert len(longest) == 2000
    urls = ['https://example.org/page', 'http://example.org/other', longest]
    chunks = await chat.turn(
        'read these',
        'a1',
        features={'web_search': enabled},
        files=[
            {'type': 'url', 'url': url, 'name': 'Page'}
            for url in [
                None,
                '',
                'ftp://example.org',
                'javascript:alert(1)',
                '/relative',
                'https://',
                'https://[invalid',
                longest + 'a',
                *urls,
                urls[0],
            ]
        ]
        + [{'type': 'text', 'url': 'https://example.org/ingested'}],
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert sent['urls'] == urls
    expected = {**WEB_SEARCH_OFF, 'web_search': 'auto', 'fetch': 'auto'} if allowed and enabled else WEB_SEARCH_OFF
    assert sent['tools'] == expected


@pytest.mark.asyncio
async def test_attached_urls_stop_at_twenty_distinct_pages(chat: Chat) -> None:
    urls = [f'https://example.org/{index}' for index in range(21)]
    await chat.turn('read', 'a1', files=[{'type': 'url', 'url': url} for url in [urls[0], *urls]])
    assert chat.mutations()[-1][1]['input']['urls'] == urls[:20]


@pytest.mark.asyncio
async def test_empty_attachment_fields_are_omitted(chat: Chat) -> None:
    await chat.turn('read', 'a1', files=[{'type': 'url', 'url': 'file:///tmp/private'}])
    sent = chat.mutations()[-1][1]['input']
    assert 'urls' not in sent
    assert 'texts' not in sent


@pytest.fixture
def stored_texts(monkeypatch: pytest.MonkeyPatch) -> dict[str, SimpleNamespace]:
    records = {
        'n1': SimpleNamespace(id='n1', user_id='alice', title='My note', data={'content': {'md': 'Note body'}}),
        'c1': SimpleNamespace(
            id='c1',
            user_id='alice',
            title='My chat',
            folder_id=None,
            chat={
                'history': {
                    'currentId': 'a',
                    'messages': {
                        'u': {'role': 'user', 'content': 'Question', 'parentId': None},
                        'a': {'role': 'assistant', 'content': 'Answer', 'parentId': 'u'},
                        'other': {'role': 'assistant', 'content': 'Other branch', 'parentId': 'u'},
                    },
                }
            },
        ),
    }
    monkeypatch.setattr(
        agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=SimpleNamespace(id='alice', role='user'))
    )
    monkeypatch.setattr(agent_v2.Notes, 'get_note_by_id', AsyncMock(side_effect=records.get))
    monkeypatch.setattr(agent_v2.Chats, 'get_chat_by_id', AsyncMock(side_effect=records.get))
    monkeypatch.setattr(agent_v2.AccessGrants, 'has_access', AsyncMock(return_value=False))
    monkeypatch.setattr(agent_v2.Folders, 'get_folder_by_id', AsyncMock(return_value=None))
    monkeypatch.setattr(agent_v2, 'has_folder_access', AsyncMock(return_value=False))
    return records


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'kind,item_id,text', [('note', 'n1', 'Note body'), ('chat', 'c1', 'user: Question\n\nassistant: Answer')]
)
@pytest.mark.parametrize('access', ['owner', 'admin', 'grant'])
@pytest.mark.parametrize('bypass', [False, True])
async def test_attached_texts_use_upstream_access_and_stored_titles(
    chat: Chat,
    stored_texts: dict,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    item_id: str,
    text: str,
    access: str,
    bypass: bool,
) -> None:
    monkeypatch.setenv('BYPASS_ADMIN_ACCESS_CONTROL', str(bypass).lower())
    item = stored_texts[item_id]
    if access != 'owner':
        item.user_id = 'bob'
    if access == 'admin':
        monkeypatch.setattr(
            agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=SimpleNamespace(id='alice', role='admin'))
        )
    agent_v2.AccessGrants.has_access.return_value = access == 'grant'
    chunks = await chat.turn('read', 'a1', files=[{'type': kind, 'id': item_id, 'name': 'Stale title'}])
    assert not any('error' in chunk for chunk in chunks)
    if access != 'owner' and kind == 'chat':
        # Neither admin status nor a snapshot grant gives access to the live chat.
        assert 'texts' not in chat.mutations()[-1][1]['input']
        assert notices(chat) == [{'notices': ["Chat 'Stale title' is not accessible and was skipped."], 'removed': []}]
        agent_v2.AccessGrants.has_access.assert_not_awaited()
        return
    if access == 'admin' and kind == 'note':
        assert 'texts' not in chat.mutations()[-1][1]['input']
        assert notices(chat)[0]['notices'] == ["Note 'Stale title' is not accessible and was skipped."]
        agent_v2.AccessGrants.has_access.assert_awaited_once_with(
            user_id='alice',
            resource_type='note',
            resource_id=item_id,
            permission='read',
        )
        return
    assert chat.mutations()[-1][1]['input']['texts'] == [
        {'id': f'{kind}:{item_id}', 'kind': kind, 'title': item.title, 'text': text, 'length': len(text)}
    ]
    agent_v2.Users.get_user_by_id.assert_awaited_once_with('alice')
    if access == 'grant':
        agent_v2.AccessGrants.has_access.assert_awaited_once_with(
            user_id='alice',
            resource_type='note',
            resource_id=item_id,
            permission='read',
        )
    else:
        agent_v2.AccessGrants.has_access.assert_not_awaited()
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert [(source['source']['id'], source['n']) for source in sources] == [(f'{kind}:{item_id}', 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize('folder_exists,allowed', [(True, True), (True, False), (False, False)])
async def test_attached_chat_uses_folder_read_access(
    chat: Chat, stored_texts: dict, folder_exists: bool, allowed: bool
) -> None:
    stored_texts['c1'].user_id, stored_texts['c1'].folder_id = 'bob', 'folder'
    folder = SimpleNamespace(id='folder') if folder_exists else None
    agent_v2.Folders.get_folder_by_id.return_value = folder
    agent_v2.has_folder_access.return_value = allowed
    chunks = await chat.turn('read', 'a1', files=[{'type': 'chat', 'id': 'c1', 'name': 'Shared chat'}])
    agent_v2.AccessGrants.has_access.assert_not_awaited()
    agent_v2.Folders.get_folder_by_id.assert_awaited_once_with('folder')
    if folder_exists:
        agent_v2.has_folder_access.assert_awaited_once_with('alice', folder, 'read', db=None)
    else:
        agent_v2.has_folder_access.assert_not_awaited()
    if allowed:
        assert chat.mutations()[-1][1]['input']['texts'][0]['id'] == 'chat:c1'
        assert not any('error' in chunk for chunk in chunks)
    else:
        assert 'texts' not in chat.mutations()[-1][1]['input']
        assert notices(chat)[0]['notices'] == ["Chat 'Shared chat' is not accessible and was skipped."]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,item_id,noun', [('note', 'n1', 'Note'), ('chat', 'c1', 'Chat')])
@pytest.mark.parametrize(
    'reason,notice,removed',
    [
        ('missing', "{noun} 'Attached title' no longer exists and was removed from this chat.", True),
        ('denied', "{noun} 'Attached title' is not accessible and was skipped.", False),
        ('unknown-user', "{noun} 'Attached title' is not accessible and was skipped.", False),
    ],
)
async def test_unreadable_text_attachment_is_left_out_with_a_notice(
    chat: Chat, stored_texts: dict, kind: str, item_id: str, noun: str, reason: str, notice: str, removed: bool
) -> None:
    if reason == 'missing':
        del stored_texts[item_id]
    elif reason == 'denied':
        stored_texts[item_id].user_id = 'bob'
    else:
        agent_v2.Users.get_user_by_id.return_value = None
    chunks = await chat.turn('read', 'a1', files=[{'type': kind, 'id': item_id, 'name': 'Attached title'}])
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert 'texts' not in sent
    assert sent['text'] == 'read\n\nAttachment status:\nnot available, left out: Attached title'
    assert notices(chat) == [{'notices': [notice.format(noun=noun)], 'removed': [item_id] if removed else []}]


@pytest.mark.asyncio
async def test_attached_chat_strips_details_and_replaces_documents(chat: Chat, stored_texts: dict) -> None:
    history = stored_texts['c1'].chat['history']
    history['messages']['a']['content'] = (
        '<details type="reasoning"><summary>Thoughts</summary>private\nthought</details>'
        'Here is the report.\n'
        '<document format="html" title="A &amp; B > C"><p>PDF body</p></document>\n'
        "<document title='Second' format='markdown'># Other body</document>"
        '<details type="tool_calls" arguments="a > b">hidden output</details>'
    )
    history['messages']['empty'] = {'role': 'assistant', 'parentId': 'a', 'content': '<details>only tools</details>  '}
    history['currentId'] = 'empty'
    await chat.turn('read', 'a1', files=[{'type': 'chat', 'id': 'c1'}])
    text = chat.mutations()[-1][1]['input']['texts'][0]['text']
    assert text == 'user: Question\n\nassistant: Here is the report.\n[document: A & B > C]\n[document: Second]'


@pytest.mark.parametrize(
    'text,expected',
    [
        ('Claim [1]. Grouped [2, 3]; adjacent [4][5].', 'Claim. Grouped; adjacent.'),
        ('Hash [6#p3], mail card [#7], fullwidth 【8】 and 【9†L1-L4】.', 'Hash, mail card, fullwidth and.'),
        ('Code `arr[1]` and\n```\nx = b[2]\n```\nkept [3].', 'Code `arr[1]` and\n```\nx = b[2]\n```\nkept.'),
        (
            'Footnote [^1], link [docs], year [2024a] and [ ] stay.',
            'Footnote [^1], link [docs], year [2024a] and [ ] stay.',
        ),
    ],
)
def test_history_text_loses_its_citation_markers_outside_code(text: str, expected: str) -> None:
    assert agent_v2._uncited(text) == expected


@pytest.mark.asyncio
async def test_attached_chat_and_earlier_conversation_are_sent_without_citation_markers(
    chat: Chat, stored_texts: dict
) -> None:
    stored_texts['c1'].chat['history']['messages']['a']['content'] = 'Answer [1] with `a[2]`.'
    stored_texts['chat'] = stored_chat(2)
    stored_texts['chat'].chat['history']['messages']['m2']['content'] = 'Earlier answer [3] [4].'
    await chat.turn('and now [5]?', 'a3', 'm2', files=[{'type': 'chat', 'id': 'c1'}])
    sent = chat.mutations()[-1][1]['input']
    assert sent['texts'][0]['text'] == 'user: Question\n\nassistant: Answer with `a[2]`.'
    assert sent['text'].endswith('assistant: Earlier answer.\n\n---\n\nand now [5]?')


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,item_id', [('note', 'n1'), ('chat', 'c1')])
@pytest.mark.parametrize('size', [49_999, 50_000, 50_001])
async def test_attached_text_is_cut_in_characters_and_keeps_its_full_length(
    chat: Chat, stored_texts: dict, kind: str, item_id: str, size: int
) -> None:
    text = 'é🙂' * size
    text = text[:size]
    if kind == 'note':
        stored_texts[item_id].data['content']['md'] = text
    else:
        stored_texts[item_id].chat['history'] = {'currentId': 'a', 'messages': {'a': {'role': 'user', 'content': text}}}
        text = 'user: ' + text
    await chat.turn('read', 'a1', files=[{'type': kind, 'id': item_id}])
    sent = chat.mutations()[-1][1]['input']['texts'][0]
    assert sent['text'] == text[:50_000]
    assert sent['length'] == len(text)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,message',
    [
        ('en-US', 'Attach at most 10 notes or chats.'),
        ('nl-NL', 'Voeg maximaal 10 notities of chats toe.'),
    ],
)
async def test_more_than_ten_notes_and_chats_refuses_before_sending(chat: Chat, language: str, message: str) -> None:
    files = [{'type': 'note' if index % 2 else 'chat', 'id': str(index)} for index in range(11)]
    chunks = await chat.turn('read', 'a1', files=files, user_language=language)
    assert chunks == [{'error': {'code': 'attachments_unavailable', 'message': message, 'status': 422}}]
    assert chat.status == 422
    assert chat.mutations() == []


@pytest.mark.asyncio
async def test_ten_notes_and_chats_are_allowed_together(chat: Chat, stored_texts: dict) -> None:
    files = []
    for index in range(10):
        kind, original = ('note', 'n1') if index % 2 else ('chat', 'c1')
        item = copy.deepcopy(stored_texts[original])
        item.id = f'item-{index}'
        stored_texts[item.id] = item
        files.append({'type': kind, 'id': item.id})
    chunks = await chat.turn('read', 'a1', files=files)
    assert not any('error' in chunk for chunk in chunks)
    assert [text['id'] for text in chat.mutations()[-1][1]['input']['texts']] == [
        f'{entry["type"]}:{entry["id"]}' for entry in files
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_attached_files_the_agent_cannot_read_are_left_out_with_a_notice(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    stored_files(chat, monkeypatch, ok='completed', busy='processing', broken='failed')
    files = [
        {'type': 'file', 'id': 'ok', 'name': 'goed.pdf'},
        {'type': 'file', 'id': 'busy', 'name': 'bezig.pdf'},
        {'type': 'file', 'id': 'broken', 'name': 'kapot.pdf'},
        {'type': 'file', 'id': 'deleted', 'name': 'weg.pdf'},
    ]
    # Attached in this very message too: left out like the chat's earlier files, not refused.
    chunks = await chat.turn(
        'question', 'a1', files=files, user_message={'id': 'user-a1', 'content': 'question', 'files': files}
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert [item['file_id'] for item in sent['attachments']] == ['ok']
    expected = {
        'en-US': [
            "File 'bezig.pdf' is still being processed and was skipped this time.",
            "File 'kapot.pdf' could not be processed and was skipped.",
            "File 'weg.pdf' no longer exists and was removed from this chat.",
        ],
        'nl-NL': [
            "Bestand 'bezig.pdf' wordt nog verwerkt en is deze keer overgeslagen.",
            "Bestand 'kapot.pdf' kon niet worden verwerkt en is overgeslagen.",
            "Bestand 'weg.pdf' bestaat niet meer en is uit deze chat gehaald.",
        ],
    }
    await chat.turn('question', 'a2', files=files, user_language=language)
    assert notices(chat)[-1] == {'notices': expected[language], 'removed': ['deleted']}


def seed_assistant_collection(api: FakeSoevApi, model_id: str, *readers: str) -> str:
    """The assistant's files collection, owned by bob and read by `readers` besides him and the service."""
    key = ingest.assistant_collection_key(model_id)
    seed_collection(api, key, 'Assistant files')
    api.collections[key].update(
        visibility='restricted',
        principals=sorted({'owui:service:webui', 'owui:user:bob', *readers}),
        writers=['owui:user:bob'],
        created_by='owui:user:bob',
    )
    return key


@pytest.mark.asyncio
async def test_an_assistants_file_and_knowledge_base_both_reach_the_agent(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_collection(chat.api, 'kb-a', 'Contracten')
    key = seed_assistant_collection(chat.api, 'helper', 'owui:user:alice')
    chat.api.add_document(key, 'af1', filename='handboek.txt')
    stored_files(chat, monkeypatch, af1='completed')
    chunks = await chat.turn(
        'question',
        'a1',
        model_id='helper',
        knowledge=[{'id': 'kb-a', 'type': 'collection'}, {'id': 'af1', 'type': 'file', 'name': 'handboek.txt'}],
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert sent['knowledge'] == [{'key': 'kb-a', 'name': 'Contracten'}]
    assert sent['attachments'] == [{'collection_key': key, 'file_id': 'af1', 'name': 'handboek.txt'}]
    assert notices(chat) == []


@pytest.mark.asyncio
async def test_an_assistant_split_turn_reads_the_assistants_files_not_the_llms(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = seed_assistant_collection(chat.api, 'helper', 'owui:user:alice')
    chat.api.add_document(key, 'af1', filename='handboek.txt')
    stored_files(chat, monkeypatch, af1='completed')
    await chat.turn(
        'question',
        'a1',
        model_id='vendor/some-llm',
        assistant_id='helper',
        knowledge=[{'id': 'af1', 'type': 'file', 'name': 'handboek.txt'}],
    )
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': key, 'file_id': 'af1', 'name': 'handboek.txt'}
    ]
    assert notices(chat) == []


@pytest.mark.asyncio
async def test_a_shared_assistants_file_is_read_by_a_group_member_and_skipped_for_others(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bob owns the assistant and shares it with a group; alice reads its file through that group only."""
    key = seed_assistant_collection(chat.api, 'helper', 'owui:group:juristen')
    chat.api.add_document(key, 'af1', filename='handboek.txt')
    stored_files(chat, monkeypatch, af1='completed')
    knowledge = [{'id': 'af1', 'type': 'file', 'name': 'handboek.txt'}]
    chat.api.groups['owui:group:juristen'] = {'owui:user:alice'}
    await chat.turn('question', 'a1', model_id='helper', knowledge=knowledge)
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': key, 'file_id': 'af1', 'name': 'handboek.txt'}
    ]
    chat.api.groups['owui:group:juristen'] = set()
    await chat.turn('question', 'a2', model_id='helper', knowledge=knowledge)
    assert 'attachments' not in chat.mutations()[-1][1]['input']
    assert notices(chat)[-1] == {'notices': ["File 'handboek.txt' is not accessible and was skipped."], 'removed': []}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected',
    [
        ('en-US', "File 'weg.txt' of this assistant no longer exists and was skipped."),
        ('nl-NL', "Bestand 'weg.txt' van deze assistent bestaat niet meer en is overgeslagen."),
    ],
)
async def test_a_deleted_assistant_file_gives_a_notice_and_stays_on_the_assistant(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, language: str, expected: str
) -> None:
    seed_assistant_collection(chat.api, 'helper', 'owui:user:alice')
    stored_files(chat, monkeypatch)
    chunks = await chat.turn(
        'question',
        'a1',
        model_id='helper',
        knowledge=[{'id': 'gone', 'type': 'file', 'name': 'weg.txt'}],
        user_language=language,
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert 'attachments' not in sent
    assert sent['text'] == 'question\n\nAttachment status:\nnot available, left out: weg.txt'
    assert notices(chat) == [{'notices': [expected], 'removed': []}]


@pytest.mark.asyncio
async def test_an_assistant_file_not_yet_in_its_collection_is_skipped_as_processing_and_synced(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saved before the sync landed it, or never migrated: the turn asks for a sync instead of failing."""
    scheduled = []
    from open_webui.models.soev_pending_sync import PendingSyncs

    async def mark(*args):
        scheduled.append(args)

    monkeypatch.setattr(PendingSyncs, 'mark', mark)
    seed_assistant_collection(chat.api, 'helper', 'owui:user:alice')
    stored_files(chat, monkeypatch, new='completed')
    await chat.turn('question', 'a1', model_id='helper', knowledge=[{'id': 'new', 'type': 'file', 'name': 'nieuw.txt'}])
    sent = chat.mutations()[-1][1]['input']
    assert 'attachments' not in sent
    assert sent['text'] == 'question\n\nAttachment status:\nstill processing: nieuw.txt'
    assert notices(chat)[-1]['notices'] == ["File 'nieuw.txt' is still being processed and was skipped this time."]
    assert scheduled == []


@pytest.mark.asyncio
async def test_an_assistant_file_also_attached_in_the_chat_is_sent_once(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = seed_assistant_collection(chat.api, 'helper', 'owui:user:alice')
    chat.api.add_document(key, 'af1', filename='handboek.txt')
    stored_files(chat, monkeypatch, af1='completed')
    await chat.turn(
        'question',
        'a1',
        model_id='helper',
        files=[{'type': 'file', 'id': 'af1', 'name': 'handboek.txt'}],
        knowledge=[{'id': 'af1', 'type': 'file', 'name': 'handboek.txt'}],
    )
    assert [item['file_id'] for item in chat.mutations()[-1][1]['input']['attachments']] == ['af1']


@pytest.mark.asyncio
async def test_the_models_prompt_and_the_chats_prompt_are_sent_as_their_own_instructions(chat: Chat) -> None:
    await chat.turn('question', 'a1', system_prompt='Je helpt behandelaars.', chat_system_prompt='Ik ben jurist.')
    sent = chat.mutations()[-1][1]['input']
    assert sent['assistant_instructions'] == 'Je helpt behandelaars.'
    assert sent['user_instructions'] == 'Ik ben jurist.'


@pytest.mark.asyncio
async def test_the_folders_prompt_is_sent_as_the_users_instructions(chat: Chat) -> None:
    """The middleware merges the folder's prompt into the chat's prompt (`test_agent_folder.py`)."""
    await chat.turn('question', 'a1', chat_system_prompt='Antwoord in het kort.')
    assert chat.mutations()[-1][1]['input']['user_instructions'] == 'Antwoord in het kort.'


@pytest.mark.asyncio
async def test_the_folders_knowledge_bases_follow_the_chats_and_assistants_once(chat: Chat) -> None:
    seed_collection(chat.api, 'kb-chat', 'Contracten')
    seed_collection(chat.api, 'kb-model', 'Handboek')
    seed_collection(chat.api, 'kb-folder', 'Dossier')
    await chat.turn(
        'question',
        'a1',
        files=[{'type': 'collection', 'id': 'kb-chat'}],
        knowledge=[{'id': 'kb-model'}],
        folder_knowledge=[
            {'type': 'collection', 'id': 'kb-folder', 'name': 'Dossier'},
            {'type': 'collection', 'id': 'kb-chat', 'name': 'Contracten'},
            {'type': 'collection', 'id': 'kb-model', 'name': 'Handboek'},
        ],
    )
    assert chat.mutations()[-1][1]['input']['knowledge'] == [
        {'key': 'kb-chat', 'name': 'Contracten'},
        {'key': 'kb-model', 'name': 'Handboek'},
        {'key': 'kb-folder', 'name': 'Dossier'},
    ]
    assert notices(chat) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected',
    [
        (
            'en-US',
            [
                '1 knowledge base of this folder is not accessible and was skipped.',
                '1 knowledge base of this folder no longer exists and was skipped.',
            ],
        ),
        (
            'nl-NL',
            [
                '1 kennisbank van deze map is niet toegankelijk en is overgeslagen.',
                '1 kennisbank van deze map bestaat niet meer en is overgeslagen.',
            ],
        ),
    ],
)
async def test_a_folders_unavailable_knowledge_is_counted_and_stays_on_the_folder(
    chat: Chat, language: str, expected: list[str]
) -> None:
    seed_hidden_collection(chat.api, 'kb-secret', 'Geheim')
    chunks = await chat.turn(
        'question',
        'a1',
        folder_knowledge=[{'type': 'collection', 'id': 'kb-secret'}, {'type': 'collection', 'id': 'kb-gone'}],
        user_language=language,
    )
    assert not any('error' in chunk for chunk in chunks)
    assert chat.mutations()[-1][1]['input']['knowledge'] == []
    assert notices(chat) == [{'notices': expected, 'removed': []}]


@pytest.mark.asyncio
async def test_a_folders_file_is_sent_from_its_collection_once(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    key = ingest.attachments_collection_key('alice')
    seed_collection(chat.api, key, 'Attachments')
    seed_collection(chat.api, 'kb-a', 'Contracten')
    chat.api.add_document(key, 'f-folder', filename='beleid.pdf')
    chat.api.add_document('kb-a', 'f-kb', filename='contract.pdf')
    stored_files(chat, monkeypatch, **{'f-folder': 'completed', 'f-chat': 'completed', 'f-kb': 'completed'})
    chunks = await chat.turn(
        'question',
        'a1',
        files=[{'type': 'file', 'id': 'f-chat', 'name': 'notulen.pdf'}],
        folder_knowledge=[
            {'type': 'file', 'id': 'f-folder', 'name': 'beleid.pdf'},
            {'type': 'file', 'id': 'f-chat', 'name': 'notulen.pdf'},
            {'type': 'file', 'id': 'f-kb', 'name': 'contract.pdf', 'collection': {'id': 'kb-a'}},
        ],
    )
    assert not any('error' in chunk for chunk in chunks)
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': key, 'file_id': 'f-chat', 'name': 'notulen.pdf'},
        {'collection_key': key, 'file_id': 'f-folder', 'name': 'beleid.pdf'},
        {'collection_key': 'kb-a', 'file_id': 'f-kb', 'name': 'contract.pdf'},
    ]
    assert notices(chat) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected',
    [
        ('en-US', "File 'beleid.pdf' of this folder is not accessible and was skipped."),
        ('nl-NL', "Bestand 'beleid.pdf' van deze map is niet toegankelijk en is overgeslagen."),
    ],
)
async def test_a_shared_folders_file_the_user_cannot_read_is_left_out_with_a_notice(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, language: str, expected: str
) -> None:
    """Bob's upload sits in his own attachments collection: alice is not refused, she is told it was skipped."""
    key = ingest.attachments_collection_key('bob')
    seed_hidden_collection(chat.api, key, 'Attachments')
    chat.api.add_document(key, 'f-bob', filename='beleid.pdf')
    record = SimpleNamespace(id='f-bob', user_id='bob', filename='beleid.pdf', meta={'status': 'completed'})
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', AsyncMock(return_value=record))
    chunks = await chat.turn(
        'question',
        'a1',
        folder_knowledge=[{'type': 'file', 'id': 'f-bob', 'name': 'beleid.pdf'}],
        user_language=language,
    )
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert 'attachments' not in sent
    assert sent['text'] == 'question\n\nAttachment status:\nnot available, left out: beleid.pdf'
    assert notices(chat) == [{'notices': [expected], 'removed': []}]


@pytest.mark.asyncio
async def test_a_shared_folders_file_is_read_in_the_folders_own_collection(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bob's upload in his shared folder reaches alice through the folder's collection, not his attachments."""
    seed_hidden_collection(chat.api, ingest.attachments_collection_key('bob'), 'Attachments')
    shared = ingest.folder_collection_key('folder-bob')
    seed_collection(chat.api, shared, 'Folder files')
    chat.api.add_document(shared, 'f-bob', filename='beleid.pdf')
    record = SimpleNamespace(id='f-bob', user_id='bob', filename='beleid.pdf', meta={'status': 'completed'})
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', AsyncMock(return_value=record))
    chunks = await chat.turn(
        'question',
        'a1',
        folder_knowledge=[{'type': 'file', 'id': 'f-bob', 'name': 'beleid.pdf', 'folder_id': 'folder-bob'}],
    )
    assert not any('error' in chunk for chunk in chunks)
    assert chat.mutations()[-1][1]['input']['attachments'] == [
        {'collection_key': shared, 'file_id': 'f-bob', 'name': 'beleid.pdf'}
    ]
    assert notices(chat) == []


@pytest.mark.asyncio
async def test_a_folders_note_is_sent_after_the_chats_texts(chat: Chat, stored_texts: dict) -> None:
    stored_texts['n2'] = SimpleNamespace(id='n2', user_id='alice', title='Afspraken', data={'content': {'md': 'Body'}})
    await chat.turn(
        'read',
        'a1',
        files=[{'type': 'note', 'id': 'n1'}],
        folder_knowledge=[{'type': 'note', 'id': 'n2', 'name': 'Afspraken'}, {'type': 'note', 'id': 'n1'}],
    )
    assert [text['id'] for text in chat.mutations()[-1][1]['input']['texts']] == ['note:n1', 'note:n2']
    assert notices(chat) == []


@pytest.mark.asyncio
async def test_a_folders_notes_fill_the_room_the_chat_leaves_and_never_refuse(chat: Chat, stored_texts: dict) -> None:
    files = []
    for index in range(9):
        item = copy.deepcopy(stored_texts['n1'])
        item.id = f'item-{index}'
        stored_texts[item.id] = item
        files.append({'type': 'note', 'id': item.id})
    for note_id in ('f1', 'f2'):
        stored_texts[note_id] = SimpleNamespace(id=note_id, user_id='alice', title=note_id, data={'content': {}})
    folder = [{'type': 'note', 'id': 'f1', 'name': 'Eerste'}, {'type': 'note', 'id': 'f2', 'name': 'Tweede'}]
    chunks = await chat.turn('read', 'a1', files=files, folder_knowledge=folder, user_language='nl-NL')
    assert not any('error' in chunk for chunk in chunks)
    assert [text['id'] for text in chat.mutations()[-1][1]['input']['texts']][-1] == 'note:f1'
    assert len(chat.mutations()[-1][1]['input']['texts']) == 10
    assert notices(chat)[-1]['notices'] == [
        "Notitie 'Tweede' van deze map is overgeslagen: een bericht leest maximaal 10 notities of chats."
    ]


@pytest.fixture
def attached_folder(monkeypatch: pytest.MonkeyPatch, stored_texts: dict) -> SimpleNamespace:
    """Bob's folder `Project`, attached to alice's chat through # or drag and drop."""
    folder = SimpleNamespace(
        id='folder-1',
        name='Project',
        user_id='bob',
        parent_id=None,
        data={'files': [{'type': 'collection', 'id': 'kb-project'}, {'type': 'note', 'id': 'n1'}]},
    )
    agent_v2.Folders.get_folder_by_id.side_effect = {'folder-1': folder}.get
    monkeypatch.setattr(
        agent_v2, 'get_owner_accessible_folder_files', AsyncMock(side_effect=lambda found: found.data['files'])
    )
    return folder


@pytest.mark.asyncio
async def test_an_attached_folder_sends_its_items(chat: Chat, attached_folder: SimpleNamespace) -> None:
    seed_collection(chat.api, 'kb-project', 'Project')
    agent_v2.has_folder_access.return_value = True
    files = [{'type': 'folder', 'id': 'folder-1', 'name': 'Project'}, {'type': 'collection', 'id': 'kb-project'}]
    await chat.turn('read', 'a1', files=files, folder_knowledge=[{'type': 'note', 'id': 'n1'}])
    sent = chat.mutations()[-1][1]['input']
    assert sent['knowledge'] == [{'key': 'kb-project', 'name': 'Project'}]
    assert [text['id'] for text in sent['texts']] == ['note:n1']
    agent_v2.has_folder_access.assert_awaited_once_with('alice', attached_folder, 'read', db=None)
    assert notices(chat) == []


@pytest.mark.asyncio
async def test_an_attached_folder_the_user_cannot_read_is_left_out_with_a_notice(
    chat: Chat, attached_folder: SimpleNamespace
) -> None:
    seed_collection(chat.api, 'kb-project', 'Project')
    files = [{'type': 'folder', 'id': 'folder-1', 'name': 'Project'}, {'type': 'folder', 'id': 'folder-gone'}]
    chunks = await chat.turn('read', 'a1', files=files)
    assert not any('error' in chunk for chunk in chunks)
    sent = chat.mutations()[-1][1]['input']
    assert sent['knowledge'] == []
    assert 'texts' not in sent
    assert notices(chat) == [
        {
            'notices': [
                "Folder 'Project' is not accessible and was skipped.",
                'A folder no longer exists and was removed from this chat.',
            ],
            'removed': ['folder-gone'],
        }
    ]


@pytest.mark.asyncio
async def test_an_assistants_notes_and_chats_are_sent_after_the_chats_and_folders(
    chat: Chat, stored_texts: dict
) -> None:
    stored_texts['n2'] = SimpleNamespace(id='n2', user_id='alice', title='Map', data={'content': {'md': 'Body'}})
    await chat.turn(
        'read',
        'a1',
        files=[{'type': 'note', 'id': 'n1'}],
        folder_knowledge=[{'type': 'note', 'id': 'n2'}],
        knowledge=[{'type': 'chat', 'id': 'c1', 'name': 'My chat'}, {'type': 'note', 'id': 'n1'}],
    )
    assert [text['id'] for text in chat.mutations()[-1][1]['input']['texts']] == ['note:n1', 'note:n2', 'chat:c1']
    assert notices(chat) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected',
    [
        (
            'en-US',
            [
                "Note 'Geheim' is not accessible and was skipped.",
                "Note 'Oud' of this assistant no longer exists and was skipped.",
            ],
        ),
        (
            'nl-NL',
            [
                "Notitie 'Geheim' is niet toegankelijk en is overgeslagen.",
                "Notitie 'Oud' van deze assistent bestaat niet meer en is overgeslagen.",
            ],
        ),
    ],
)
async def test_an_assistants_unreadable_notes_are_left_out_with_a_notice_and_stay(
    chat: Chat, stored_texts: dict, monkeypatch: pytest.MonkeyPatch, language: str, expected: list[str]
) -> None:
    """Read as the chatting user: the assistant owner's private note is not shared with them."""
    stored_texts['n1'].user_id = 'bob'
    monkeypatch.setattr(Chats, 'update_chat_by_id', AsyncMock())
    chunks = await chat.turn(
        'read',
        'a1',
        knowledge=[{'type': 'note', 'id': 'n1', 'name': 'Geheim'}, {'type': 'note', 'id': 'gone', 'name': 'Oud'}],
        user_language=language,
    )
    assert not any('error' in chunk for chunk in chunks)
    assert 'texts' not in chat.mutations()[-1][1]['input']
    assert notices(chat) == [{'notices': expected, 'removed': []}]
    Chats.update_chat_by_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_chat_folder_and_assistant_texts_share_ten_and_the_assistants_give_way(
    chat: Chat, stored_texts: dict
) -> None:
    files = []
    for index in range(8):
        item = copy.deepcopy(stored_texts['n1'])
        item.id = f'item-{index}'
        stored_texts[item.id] = item
        files.append({'type': 'note', 'id': item.id})
    for note_id in ('f1', 'a1', 'a2'):
        stored_texts[note_id] = SimpleNamespace(id=note_id, user_id='alice', title=note_id, data={'content': {}})
    chunks = await chat.turn(
        'read',
        'a1',
        files=files,
        folder_knowledge=[{'type': 'note', 'id': 'f1'}],
        knowledge=[{'type': 'note', 'id': 'a1'}, {'type': 'note', 'id': 'a2', 'name': 'Tweede'}],
    )
    assert not any('error' in chunk for chunk in chunks)
    assert [text['id'] for text in chat.mutations()[-1][1]['input']['texts']][-2:] == ['note:f1', 'note:a1']
    assert notices(chat)[-1]['notices'] == ["Note 'Tweede' was skipped: a message reads at most 10 notes or chats."]


@pytest.mark.asyncio
async def test_an_assistants_folder_sends_its_items(chat: Chat, attached_folder: SimpleNamespace) -> None:
    seed_collection(chat.api, 'kb-project', 'Project')
    agent_v2.has_folder_access.return_value = True
    await chat.turn('read', 'a1', knowledge=[{'type': 'folder', 'id': 'folder-1', 'name': 'Project'}])
    sent = chat.mutations()[-1][1]['input']
    assert sent['knowledge'] == [{'key': 'kb-project', 'name': 'Project'}]
    assert [text['id'] for text in sent['texts']] == ['note:n1']
    agent_v2.has_folder_access.assert_awaited_once_with('alice', attached_folder, 'read', db=None)


@pytest.mark.asyncio
async def test_an_assistants_unavailable_folder_gives_a_notice_and_stays_on_the_assistant(
    chat: Chat, attached_folder: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Chats, 'update_chat_by_id', AsyncMock())
    knowledge = [
        {'type': 'folder', 'id': 'folder-1', 'name': 'Project'},
        {'type': 'folder', 'id': 'gone', 'name': 'Oud'},
    ]
    chunks = await chat.turn('read', 'a1', knowledge=knowledge)
    assert not any('error' in chunk for chunk in chunks)
    assert notices(chat) == [
        {
            'notices': [
                "Folder 'Project' is not accessible and was skipped.",
                "Folder 'Oud' of this assistant no longer exists and was skipped.",
            ],
            'removed': [],
        }
    ]
    Chats.update_chat_by_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_browsers_time_zone_is_sent_as_the_zone(chat: Chat) -> None:
    await chat.turn('question', 'a1', variables={'{{CURRENT_TIMEZONE}}': 'Europe/Amsterdam'})
    assert chat.mutations()[-1][1]['input']['zone'] == 'Europe/Amsterdam'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'variables',
    [None, {}, {'{{CURRENT_TIMEZONE}}': ''}, {'{{CURRENT_TIMEZONE}}': 'Not/AZone'}, {'{{CURRENT_TIMEZONE}}': 3}],
    ids=['no-variables', 'no-zone', 'empty', 'unknown', 'not-a-string'],
)
async def test_no_known_time_zone_sends_no_zone(chat: Chat, variables: dict | None) -> None:
    await chat.turn('question', 'a1', variables=variables)
    assert 'zone' not in chat.mutations()[-1][1]['input']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('features', 'state'),
    [
        ({'web_search': True, 'web_search_required': True}, 'required'),
        ({'web_search': True}, 'auto'),
        ({'web_search': True, 'web_search_required': False}, 'auto'),
        ({'web_search': False}, 'off'),
        ({'web_search': False, 'web_search_required': True}, 'off'),
        ({}, 'off'),
    ],
    ids=['always', 'auto', 'auto-explicit', 'off', 'off-ignores-required', 'absent'],
)
async def test_the_web_search_control_sends_its_state_on_every_turn(chat: Chat, features: dict, state: str) -> None:
    await chat.turn('question', 'a1', features=features)
    assert chat.mutations()[-1][1]['input']['tools'] == {
        **WEB_SEARCH_OFF,
        'web_search': state,
        'fetch': 'off' if state == 'off' else 'auto',
    }


@pytest.mark.parametrize(
    ('features', 'state'),
    [
        ({'web_search': True, 'web_search_required': True}, 'required'),
        ({'web_search': True}, 'auto'),
        ({'web_search': False}, 'off'),
        (None, 'off'),
    ],
    ids=['always', 'auto', 'off', 'no-features'],
)
def test_tools_maps_the_web_search_features_to_tool_states(features: dict | None, state: str) -> None:
    assert agent_v2._tools({'features': features}, True, False, False, False, False) == {
        'tools': {**WEB_SEARCH_OFF, 'web_search': state, 'fetch': 'off' if state == 'off' else 'auto'}
    }


@pytest.mark.parametrize('state', ['off', 'auto', 'required', 'unexpected', True, None])
@pytest.mark.parametrize('allowed', [False, True])
def test_live_document_states_are_gated_on_the_server(state, allowed):
    tools = agent_v2._tools({'features': {'live_documents': state}}, False, allowed, False, False, False)['tools']
    expected = state if allowed and state in ('auto', 'required') else 'off'
    assert tools == {
        **WEB_SEARCH_OFF,
        'search_live_documents': expected,
        'list_live_folder': expected,
        'attach_live_document': expected,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['auto', 'required'])
@pytest.mark.parametrize('setup_fails', [False, True])
async def test_live_document_tools_follow_collection_setup(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, state: str, setup_fails: bool
) -> None:
    monkeypatch.setattr(agent_v2, '_live_documents_allowed', AsyncMock(return_value=True))
    collection = AsyncMock(
        return_value='owui-attachments-alice',
        side_effect=RuntimeError('collection unavailable') if setup_fails else None,
    )
    monkeypatch.setattr(agent_v2.live_documents, 'attachment_collection', collection)
    await chat.turn('question', 'a1', features={'live_documents': state, 'web_search': True})
    collection.assert_awaited_once()
    sent = chat.mutations()[-1][1]['input']
    expected = 'off' if setup_fails else state
    assert sent['tools'] == {
        **WEB_SEARCH_OFF,
        'web_search': 'auto',
        'fetch': 'auto',
        'search_live_documents': expected,
        'list_live_folder': expected,
        'attach_live_document': expected,
    }
    if setup_fails:
        assert 'attachment_collection' not in sent
        assert 'live documents unavailable this turn' in sent['text']
    else:
        assert sent['attachment_collection'] == 'owui-attachments-alice'


@pytest.mark.parametrize('features', [{'web_search': True, 'web_search_required': True}, {'web_search': True}])
def test_tools_sends_off_when_owui_does_not_allow_web_search(features: dict) -> None:
    assert agent_v2._tools({'features': features}, False, False, False, False, False) == {'tools': WEB_SEARCH_OFF}


@pytest.mark.asyncio
async def test_a_disallowed_turn_asks_the_agent_for_no_web_search(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_v2, '_web_search_allowed', AsyncMock(return_value=False))
    await chat.turn('question', 'a1', features={'web_search': True, 'web_search_required': True})
    assert chat.mutations()[-1][1]['input']['tools'] == WEB_SEARCH_OFF


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('enabled', 'role', 'permitted', 'allowed'),
    [
        (False, 'admin', True, False),
        (True, 'admin', False, False),
        (True, 'user', True, True),
        (True, 'user', False, False),
        (True, None, True, False),
    ],
    ids=['tenant-off', 'admin', 'user-permitted', 'user-denied', 'unknown-user'],
)
async def test_web_search_allowed_needs_the_tenant_setting_and_the_users_permission(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, role: str | None, permitted: bool, allowed: bool
) -> None:
    async def config_get(key: str, default=None):
        return {'web.search.enable': enabled, 'user.permissions': {}}.get(key, default)

    user = SimpleNamespace(id='u1', role=role) if role else None
    monkeypatch.setattr(agent_v2.Config, 'get', config_get)
    monkeypatch.setattr(agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=user))
    monkeypatch.setattr(agent_v2, 'has_permission', AsyncMock(return_value=permitted))
    assert await agent_v2._web_search_allowed('u1') is allowed


@pytest.mark.asyncio
async def test_absent_or_blank_prompts_send_no_instructions(chat: Chat) -> None:
    await chat.turn('question', 'a1', system_prompt=' ', chat_system_prompt=None)
    assert chat.mutations()[-1][1]['input'] == {
        'text': 'question',
        'knowledge': [],
        'documents': 'off',
        'tools': WEB_SEARCH_OFF,
    }


@pytest.mark.asyncio
async def test_interrupted_input_resumes_before_one_new_input(chat: Chat) -> None:
    await chat.turn('first', 'a1')
    chat.api.chat.threads['thr-1']['state'] = 'interrupted'
    chunks = await chat.turn('second', 'a2', 'a1')
    assert content(chunks) == 'Answer: second'
    assert [path for path, _ in chat.mutations()][-3:] == [
        '/v1/chat/threads/thr-1/inputs',
        '/v1/chat/threads/thr-1/resume',
        '/v1/chat/threads/thr-1/inputs',
    ]
    assert [
        event['payload']['payload']['text']
        for event in chat.api.chat.threads['thr-1']['events']
        if event['type'] == 'input'
    ] == ['first', 'second']
    assert chat.bookmark('a2')['position'] == 5


@pytest.mark.asyncio
async def test_running_input_is_reported_without_resume_or_cancel(chat: Chat) -> None:
    await chat.turn('first', 'a1')
    chat.api.chat.threads['thr-1']['state'] = 'running'
    chunks = await chat.turn('second', 'a2', 'a1')
    assert chunks == [agent_v2._error('thread_active', diagnostics={'status': 409, 'upstream_status': 409})]
    assert chat.status == 409
    assert len(chat.mutations()) == 2


SOURCE = {
    'id': 'source-a',
    'ref': 'document',
    'text': 'quoted passage',
    'properties': {'title': 'Document', 'page_numbers': [2]},
}
RECT = {'page': 2, 'x0': 10, 'y0': 20.5, 'x1': 100, 'y1': 50}


def test_chunks_share_a_document_number_without_losing_text() -> None:
    """Keep chunk identity and text while sharing the document's citation number."""
    citations = agent_v2.Citations()
    first = citations.add(SOURCE)
    second = citations.add({**SOURCE, 'id': 'source-b', 'text': 'another passage'})
    assert first is not None and second is not None
    assert first['source']['id'] == second['source']['id'] == 'document'
    assert first['metadata'][0]['source'] == second['metadata'][0]['source'] == 'document'
    assert [item['metadata'][0]['chunk_id'] for item in (first, second)] == ['source-a', 'source-b']
    assert [item['document'] for item in (first, second)] == [['quoted passage'], ['another passage']]
    assert first['n'] == second['n'] == 1
    assert citations.add(SOURCE) is None


# [Claude] What the thread API serves: elements in a tool output, and an answer whose text carries no markers,
# its citations beside it as positions with real ids.
DOCUMENT = {'type': 'document', 'id': 'document', 'title': 'Document'}
CHUNK = {'type': 'chunk', 'id': 'source-a', 'ref': 'document', 'text': 'quoted passage', 'pages': [2]}


def document(id: str, title: str, **fields: Any) -> dict:
    return {'type': 'document', 'id': id, 'title': title, **fields}


def chunk(id: str, ref: str = 'document', text: str = 'quoted passage', **fields: Any) -> dict:
    return {'type': 'chunk', 'id': id, 'ref': ref, 'text': text, **fields}


def found(*elements: dict, call_id: str = 'c0') -> tuple[str, dict]:
    return ('tool_output', {'call_id': call_id, 'elements': list(elements)})


def cited(at: int, source: str, document: str = 'document') -> dict:
    return {'at': at, 'status': 'resolved', 'source': source, 'document': document}


def answered(text: str, *citations: dict, **payload: Any) -> tuple[str, dict]:
    return ('model_output', {'content': text, 'citations': list(citations), **payload})


def in_order(socket: list[dict]) -> bool:
    """[Claude] Whether each document's first `source` event arrives in the order of its number."""
    numbers = {}
    for event in socket:
        if event['type'] == 'source':
            numbers.setdefault(event['data']['metadata'][0]['source'], event['data']['n'])
    return list(numbers.values()) == list(range(1, len(numbers) + 1))


def panel(chunks: list[dict], socket: list[dict]) -> list[int]:
    """[Claude] The numbers the message's source pill lists, as `citedCitations` does: each `[N]` in the answer
    that names a source sent to the message. The sources must arrive in number order, as stored chats without `n`
    resolve `[N]` by position."""
    assert in_order(socket)
    sent = {event['data']['n'] for event in socket if event['type'] == 'source'}
    return sorted({n for marker in re.findall(r'\[(\d+)\]', content(chunks)) if (n := int(marker)) in sent})


@pytest.mark.asyncio
@pytest.mark.parametrize('streamed', [False, True])
@pytest.mark.parametrize('kind,item_id,route', [('note', 'n1', 'notes'), ('chat', 'c1', 'c')])
async def test_attached_text_citations_emit_numbered_markers_and_local_source_links(
    chat: Chat, stored_texts: dict, streamed: bool, kind: str, item_id: str, route: str
) -> None:
    text = 'Note body' if kind == 'note' else 'user: Question\n\nassistant: Answer'
    text_id = f'{kind}:{item_id}'
    citation = cited(6, f'{text_id}#0-{len(text)}', text_id)
    chat.api.chat.turns = [
        [
            *([('delta', {'text': 'Answer'}), ('citation', citation)] if streamed else []),
            answered('Answer.', citation),
        ]
    ]
    chunks = await chat.turn('read', 'a1', files=[{'type': kind, 'id': item_id}])
    assert content(chunks) == 'Answer [1].'
    (source,) = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert source['source'] == {'id': text_id, 'name': stored_texts[item_id].title, 'url': f'/{route}/{item_id}'}
    assert source['document'] == [text]
    assert source['metadata'][0]['chunk_id'] == citation['source']
    assert source['n'] == 1
    assert panel(chunks, chat.socket) == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize('branch', [False, True])
async def test_attached_text_citations_are_seeded_from_root_inputs_at_the_parent(
    chat: Chat, stored_texts: dict, branch: bool
) -> None:
    chat.api.chat.turns = [[found(DOCUMENT, CHUNK), answered('First.')]]
    await chat.turn('read', 'a1', files=[{'type': 'note', 'id': 'n1'}])
    if branch:
        await chat.turn('later', 'a2', 'a1', files=[{'type': 'chat', 'id': 'c1'}])
    chat.socket.clear()
    chat.api.chat.turns = [[answered('Answer.', cited(6, 'note:n1#0-9', 'note:n1'), cited(6, 'source-a'))]]
    chunks = await chat.turn('again', 'regenerated', 'a1')
    assert content(chunks) == 'Answer [1] [2].'
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert {source['source']['id'] for source in sources} == {'note:n1', 'document'}
    note = next(source for source in sources if source['source']['id'] == 'note:n1')
    assert note['source']['url'] == '/notes/n1'
    assert note['document'] == ['Note body']
    assert panel(chunks, chat.socket) == [1, 2]
    if branch:
        assert chat.mutations()[-2][0] == '/v1/chat/threads/thr-1/fork'


@pytest.mark.asyncio
async def test_attached_text_seeding_ignores_child_streams_and_future_inputs() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    text = {'id': 'note:n1', 'kind': 'note', 'title': 'Note', 'text': 'body', 'length': 4}
    await turn._seed_sources(
        [
            {'position': 1, 'type': 'input', 'stream': 'child', 'payload': {'payload': {'texts': [text]}}},
            {'position': 3, 'type': 'input', 'stream': 'root', 'payload': {'payload': {'texts': [text]}}},
        ],
        2,
    )
    assert turn.citations.sources == {}


@pytest.mark.asyncio
async def test_attached_text_is_sent_before_the_tool_sources_numbered_after_it(chat: Chat, stored_texts: dict) -> None:
    chat.api.chat.turns = [[found(DOCUMENT, CHUNK), answered('From the doc.', cited(12, 'source-a'))]]
    chunks = await chat.turn('read', 'a1', files=[{'type': 'note', 'id': 'n1'}])
    assert content(chunks) == 'From the doc [2].'
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert [(source['source']['id'], source['n']) for source in sources] == [('note:n1', 1), ('document', 2)]
    assert panel(chunks, chat.socket) == [2]


@pytest.mark.asyncio
async def test_new_text_attachments_follow_previously_numbered_sources(chat: Chat, stored_texts: dict) -> None:
    chat.api.chat.turns = [[found(DOCUMENT, CHUNK), answered('First.', cited(5, 'source-a'))]]
    await chat.turn('first', 'a1')
    chat.socket.clear()
    stored_texts['n1'].data['content']['md'] = 'n' * 50_001
    chat.api.chat.turns = [[answered('Note.', cited(4, 'note:n1#0-50000', 'note:n1'))]]
    chunks = await chat.turn('read', 'a2', 'a1', files=[{'type': 'note', 'id': 'n1'}])
    assert content(chunks) == 'Note [2].'
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert [(source['source']['id'], source['n']) for source in sources] == [('document', 1), ('note:n1', 2)]
    assert sources[-1]['document'] == ['n' * 50_000]


@pytest.mark.asyncio
async def test_document_numbers_survive_seeded_turns(chat: Chat) -> None:
    """Number documents by first appearance across chunks and seeded turns."""
    chunks = [chunk(f'chunk-{index}') for index in range(3)]
    second = document('second', 'Second')
    chat.api.chat.turns = [
        [
            found(DOCUMENT, *chunks, second, chunk('second-1', 'second')),
            answered('Eerst.', cited(5, 'chunk-0'), cited(5, 'chunk-1'), cited(5, 'second-1', 'second')),
        ]
    ]
    answer = await chat.turn('first', 'a1')
    assert content(answer) == 'Eerst [1] [2].'
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert [source['n'] for source in sources] == [1, 1, 1, 2]
    assert panel(answer, chat.socket) == [1, 2]
    chat.socket.clear()
    chat.api.chat.turns = [
        [
            found(DOCUMENT, chunk('chunk-3'), second, chunk('second-2', 'second'), document('third', 'Third')),
            found(chunk('third-1', 'third'), call_id='c1'),
            answered('Dan.', cited(3, 'chunk-0'), cited(3, 'third-1', 'third')),
        ]
    ]
    answer = await chat.turn('next', 'a2', 'a1')
    assert content(answer) == 'Dan [1] [3].'
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert [source['n'] for source in sources] == [1, 1, 1, 2, 1, 2, 3]
    assert panel(answer, chat.socket) == [1, 3]


def test_different_documents_with_the_same_title_keep_distinct_numbers() -> None:
    """Preserve document identity even though the inline renderer deduplicates titles."""
    citations = agent_v2.Citations()
    first = citations.add(SOURCE)
    second = citations.add({**SOURCE, 'id': 'source-b', 'ref': 'other-document'})
    assert first is not None and second is not None
    assert first['source']['name'] == second['source']['name']
    assert first['source']['id'] != second['source']['id']
    assert [first['n'], second['n']] == [1, 2]


@pytest.mark.parametrize('source_id', [None, '', 123, False, [], 'owui-file-id'])
def test_file_id_requires_a_nonempty_source_id(source_id: Any) -> None:
    """Only the consumer's nonempty string source ID enables a file preview."""
    properties = {'source_id': source_id, 'file_id': 'untrusted', 'title': 'owui-file-id.pdf'}
    result = agent_v2.Citations().add({**SOURCE, 'properties': properties})
    metadata = result['metadata'][0]
    if source_id == 'owui-file-id':
        assert metadata['file_id'] == source_id
    else:
        assert 'file_id' not in metadata


@pytest.mark.parametrize(
    'pages,expected',
    [
        (None, None),
        ([], None),
        ('2', None),
        ([1], 0),
        ([3, 1], 2),
        ([0], None),
        ([-1], None),
        ([1, 0], None),
        ([1, '2'], None),
        ([1.0], None),
        ([True], None),
    ],
)
def test_source_pages_require_positive_integers(pages: Any, expected: int | None) -> None:
    """Convert only a nonempty list of positive integer pages to zero-based metadata."""
    result = agent_v2.Citations().add({**SOURCE, 'properties': {'page_numbers': pages, 'page': 99}})
    metadata = result['metadata'][0]
    if expected is None:
        assert 'page' not in metadata
    else:
        assert metadata['page'] == expected
    assert 'page_numbers' not in metadata


@pytest.mark.asyncio
@pytest.mark.parametrize('as_json', [False, True])
async def test_source_preview_metadata_reaches_the_panel(chat: Chat, as_json: bool) -> None:
    """Emit viewer metadata without mutating input or retaining duplicated chunk data."""
    rects = [RECT, {**RECT, 'page': 1}, {key: value for key, value in RECT.items() if key != 'page'}]
    report = document('document', 'report.pdf', source_id='owui-file-id', source_url='https://example.org/r')
    passage = {**CHUNK, 'bboxes': json.dumps(rects) if as_json else rects, 'chunk_index': 4}
    original = copy.deepcopy(passage)
    chat.api.chat.turns = [[found(report, passage), answered('Answer', cited(6, 'source-a'))]]
    assert content(await chat.turn('question', 'a1')) == 'Answer [1]'
    source = next(event['data'] for event in chat.socket if event['type'] == 'source')
    assert source['source'] == {'id': 'document', 'name': 'report.pdf', 'url': 'https://example.org/r'}
    assert source['document'] == [CHUNK['text']]
    assert source['metadata'][0] == {
        'title': 'report.pdf',
        'source_id': 'owui-file-id',
        'source_url': 'https://example.org/r',
        'file_id': 'owui-file-id',
        'page': 1,
        'bboxes': [{**RECT, 'page': 1}, {**RECT, 'page': 0}, rects[2]],
        'source': 'document',
        'name': 'report.pdf',
        'chunk_id': 'source-a',
        'ref': 'document',
    }
    assert passage == original


@pytest.mark.asyncio
@pytest.mark.parametrize('as_json', [False, True])
async def test_mixed_bboxes_preserve_valid_rectangles(chat: Chat, as_json: bool) -> None:
    """Keep both valid rectangles when a malformed rectangle appears between them."""
    rects = [RECT, {}, {**RECT, 'page': 1}]
    passage = {**CHUNK, 'bboxes': json.dumps(rects) if as_json else rects}
    chat.api.chat.turns = [[found(DOCUMENT, passage), answered('Answer', cited(6, 'source-a'))]]
    assert content(await chat.turn('question', 'a1')) == 'Answer [1]'
    metadata = next(event['data']['metadata'][0] for event in chat.socket if event['type'] == 'source')
    assert metadata['bboxes'] == [{**RECT, 'page': 1}, {**RECT, 'page': 0}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'bboxes',
    [
        None,
        '',
        'broken json',
        'null',
        '{}',
        '[]',
        [],
        {},
        [None],
        [1],
        [{}],
        [{**RECT, 'page': 0}],
        [{**RECT, 'page': '2'}],
        [{**RECT, 'page': True}],
        [{**RECT, 'page': 1.5}],
        [{**RECT, 'x0': '10'}],
        [{**RECT, 'x0': False}],
        [{**RECT, 'x1': 10}],
        [{**RECT, 'y1': 20}],
        [None, {}, {**RECT, 'x1': 10}],
        json.dumps([None, {}, {**RECT, 'x1': 10}]),
        '[{"x0": 0, "y0": 0, "x1": 1e999, "y1": 10}]',
    ],
)
async def test_malformed_bboxes_never_fail_a_turn(chat: Chat, bboxes: Any) -> None:
    """Ignore malformed rectangle data while delivering the source and answer."""
    passage = {key: value for key, value in CHUNK.items() if key != 'pages'} | {'bboxes': bboxes}
    chat.api.chat.turns = [[found(DOCUMENT, passage), answered('Answer', cited(6, 'source-a'))]]
    assert content(await chat.turn('question', 'a1')) == 'Answer [1]'
    metadata = next(event['data']['metadata'][0] for event in chat.socket if event['type'] == 'source')
    assert 'bboxes' not in metadata
    assert 'file_id' not in metadata
    assert 'page' not in metadata


def test_absent_optional_source_properties_are_omitted() -> None:
    """Accept sources from servers that do not yet provide preview properties."""
    result = agent_v2.Citations().add({key: value for key, value in SOURCE.items() if key != 'properties'})
    assert result['metadata'][0] == {
        'source': 'document',
        'name': 'document',
        'chunk_id': 'source-a',
        'ref': 'document',
    }


@pytest.mark.asyncio
async def test_a_streamed_citation_is_placed_where_it_arrives_and_not_again_at_the_end(chat: Chat) -> None:
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': 'Text'}),
            ('citation', cited(4, 'source-a')),
            ('delta', {'text': ' tail'}),
            answered('Text tail', cited(4, 'source-a')),
        ]
    ]
    assert content(await chat.turn('question', 'a1')) == 'Text [1] tail'


@pytest.mark.asyncio
async def test_a_citation_streamed_at_the_end_of_the_text_is_not_repeated_by_the_answer(chat: Chat) -> None:
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': 'Text'}),
            ('citation', cited(4, 'source-a')),
            answered('Text', cited(4, 'source-a')),
        ]
    ]
    assert content(await chat.turn('question', 'a1')) == 'Text [1]'


@pytest.mark.asyncio
async def test_an_answer_not_streamed_gets_its_markers_at_the_served_positions(chat: Chat) -> None:
    other = document('other', 'Other')
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK, other, chunk('b-1', 'other')),
            answered('Eén, twee.', cited(3, 'source-a'), cited(9, 'b-1', 'other')),
        ]
    ]
    assert content(await chat.turn('question', 'a1')) == 'Eén [1], twee [2].'


EMPHASIS_CASES = [
    ('- **', ' Van jou →** naar', '- **[1] Van jou →** naar'),
    ('**Van jou', '**: tekst', '**Van jou [1]**: tekst'),
    ('*', '*', '*[1]*'),
    ('(__', ' x__)', '(__[1] x__)'),
    ('~~', ' oud~~', '~~[1] oud~~'),
    ('**Bold**', ' then', '**Bold** [1] then'),
    ('2**', ' x', '2** [1] x'),
    ('Text', ' tail', 'Text [1] tail'),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('before,after,expected', EMPHASIS_CASES)
async def test_a_streamed_marker_after_an_opening_emphasis_run_keeps_it_opening(
    chat: Chat, before: str, after: str, expected: str
) -> None:
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': before}),
            ('citation', cited(len(before), 'source-a')),
            ('delta', {'text': after}),
            answered(before + after, cited(len(before), 'source-a')),
        ]
    ]
    assert content(await chat.turn('question', 'a1')) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('before,after,expected', EMPHASIS_CASES)
async def test_a_served_marker_after_an_opening_emphasis_run_keeps_it_opening(
    chat: Chat, before: str, after: str, expected: str
) -> None:
    chat.api.chat.turns = [[found(DOCUMENT, CHUNK), answered(before + after, cited(len(before), 'source-a'))]]
    assert content(await chat.turn('question', 'a1')) == expected


def test_served_markers_after_streamed_text_see_the_text_before_them() -> None:
    assert agent_v2._marked('**Ja** **x**', [(9, 1)], 6) == ' **[1]x**'
    assert agent_v2._marked('Ja **x**', [(5, 1), (5, 2)], 3) == '**[1][2]x**'


@pytest.mark.asyncio
async def test_an_invalid_citation_or_an_unknown_source_gets_no_marker(chat: Chat) -> None:
    invalid = {'at': 4, 'status': 'invalid', 'reason': 'no element has id 9'}
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': 'Text'}),
            ('citation', invalid),
            ('delta', {'text': ' tail'}),
            answered('Text tail', invalid, cited(9, 'never-shown')),
        ]
    ]
    assert content(await chat.turn('question', 'a1')) == 'Text tail'


@pytest.mark.asyncio
@pytest.mark.parametrize('close_after', [None, 4])
@pytest.mark.parametrize(
    'durable,expected',
    [
        (answered('Draft.', cited(5, 'source-a'), reasoning='reason'), 'Draft [1]. Next.'),
        (answered('Revised answer.', reasoning='reason'), 'Draft Next.'),
    ],
)
async def test_durable_output_prefix_and_mismatch_do_not_cancel(
    chat: Chat, caplog: pytest.LogCaptureFixture, close_after: int | None, durable: tuple, expected: str
) -> None:
    chat.api.chat.close_after = close_after
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': 'Draft'}),
            durable,
            ('model_output', {'content': ' Next.'}),
        ]
    ]
    chunks = await chat.turn('question', 'a1')
    assert content(chunks) == expected
    assert not any('error' in chunk for chunk in chunks)
    assert len(chat.mutations()) == 1
    assert chat.bookmark('a1')['position'] == 5
    mismatch = durable[1]['content'] == 'Revised answer.'
    warnings = [record for record in caplog.records if 'disagrees' in record.message]
    assert len(warnings) == int(mismatch)
    if mismatch:
        assert warnings[0].thread_id == 'thr-1'
        assert 'Draft' not in warnings[0].message
        assert durable[1]['content'] not in warnings[0].message
        assert content(chunks, 'reasoning_content') == ''


@pytest.mark.asyncio
async def test_the_panel_lists_what_this_turn_cited_with_cumulative_numbers(chat: Chat) -> None:
    """List the sources this turn's answer cites, numbered across turns."""
    second = [document('document-b', 'Second'), chunk('source-b', 'document-b')]
    third = [document('document-c', 'Third'), chunk('source-c', 'document-c')]
    chat.api.chat.turns = [[found(DOCUMENT, CHUNK, *second), answered('First', cited(5, 'source-a'))]]
    assert panel(await chat.turn('first', 'a1'), chat.socket) == [1]
    chat.socket.clear()
    chat.api.chat.turns = [
        [
            found(*second, *third, third[1]),
            answered(
                'Second and; earlier',
                cited(6, 'source-b', 'document-b'),
                cited(10, 'source-c', 'document-c'),
                cited(19, 'source-a'),
            ),
        ]
    ]
    answer = await chat.turn('second', 'a2', 'a1')
    assert content(answer) == 'Second [2] and [3]; earlier [1]'
    assert panel(answer, chat.socket) == [1, 2, 3]
    chat.socket.clear()
    assert panel(await chat.turn('third', 'a3', 'a2'), chat.socket) == []


@pytest.mark.asyncio
@pytest.mark.parametrize('picked', [{}, {'info': {'base_model_id': 'llm'}}])
async def test_resolved_picker_model_is_sent_on_every_turn(chat: Chat, picked: dict) -> None:
    await chat.turn('first', 'a1', model=picked)
    await chat.turn('second', 'a2', 'a1', model=picked)
    await chat.turn('regenerated', 'retry', 'a1', model=picked)
    for path, body in chat.mutations():
        if path.endswith('/fork'):
            continue
        assert body['model'] == ('llm' if picked else 'custom')


@pytest.mark.asyncio
@pytest.mark.parametrize('selected_agent', [None, 'test'])
async def test_environment_routes_every_turn_to_v2(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, selected_agent: str | None
) -> None:
    monkeypatch.setattr(agent.Config, 'get', AsyncMock(return_value=selected_agent))
    for index in range(1, 3):
        chunks = await chat.turn(f'turn {index}', f'a{index}', 'a1' if index == 2 else None)
        assert content(chunks) == f'Answer: turn {index}'
    assert [path for path, _ in chat.mutations()] == ['/v1/chat/threads', '/v1/chat/threads/thr-1/inputs']
    for _, body in chat.mutations():
        assert body['model'] == 'llm'


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('continuation', [False, True])
@pytest.mark.parametrize('sse', [False, True])
async def test_refused_model_is_named_without_retry_or_default(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, stream: bool, continuation: bool, sse: bool
) -> None:
    if continuation:
        await chat.turn('first', 'a1')
    problem = {
        'code': 'invalid_field',
        'constraint': 'chat:model',
        'detail': 'private upstream detail',
    }
    if sse:
        chat.api.chat.turns = [[('error', problem)]]
    else:
        original = chat.api.chat.handle

        def refuse(request: httpx.Request, body: dict | None, owner: tuple[str, str | None]) -> httpx.Response:
            if request.method == 'POST':
                chat.api.chat.requests.append(request)
                return httpx.Response(422, json=problem, headers={'Content-Type': 'application/problem+json'})
            return original(request, body, owner)

        monkeypatch.setattr(chat.api.chat, 'handle', refuse)
    kwargs = {'model': {'info': {'base_model_id': 'refused-model'}}}
    if stream:
        result = (await chat.turn('question', 'a2', 'a1' if continuation else None, **kwargs))[-1]
    else:
        response = await chat.response('question', 'a2', 'a1' if continuation else None, stream=False, **kwargs)
        assert isinstance(response, JSONResponse) and response.status_code == 422
        result = json.loads(response.body)
    assert result['error']['code'] == 'invalid_field'
    assert 'refused-model' in result['error']['message']
    assert 'private upstream detail' not in str(result)
    assert len(chat.mutations()) == (2 if continuation else 1)
    assert chat.mutations()[-1][1]['model'] == 'refused-model'


def refuse_turns(chat: Chat, monkeypatch: pytest.MonkeyPatch, problem: dict) -> None:
    """soev-api refuses every new turn with this 422 problem."""
    original = chat.api.chat.handle

    def refuse(request: httpx.Request, body: dict | None, owner: tuple[str, str | None]) -> httpx.Response:
        if request.method == 'POST':
            chat.api.chat.requests.append(request)
            return httpx.Response(422, json=problem, headers={'Content-Type': 'application/problem+json'})
        return original(request, body, owner)

    monkeypatch.setattr(chat.api.chat, 'handle', refuse)


# Per agent refusal reason, per language: words its message must carry; whether the agent's detail is shown.
REASONS = {
    'knowledge_unavailable': ({'en-US': 'knowledge bases', 'nl-NL': 'kennisbanken'}, False),
    'attachments_unreadable': ({'en-US': 'attached files', 'nl-NL': 'bijlagen'}, True),
    'unknown_model': ({'en-US': '"picked-model"', 'nl-NL': '"picked-model"'}, False),
    'not_chat_model': ({'en-US': 'not a chat model', 'nl-NL': 'geen chatmodel'}, False),
    'model_required': ({'en-US': 'no model', 'nl-NL': 'geen model'}, False),
    'tool_unsupported': ({'en-US': 'cannot use a tool', 'nl-NL': 'hulpmiddel'}, True),
    'credential_not_live': ({'en-US': 'expired', 'nl-NL': 'verlopen'}, False),
    'tool_sources': ({'en-US': 'external connections', 'nl-NL': 'externe koppelingen'}, True),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
@pytest.mark.parametrize('reason', sorted(REASONS))
async def test_an_agent_refusal_shows_its_reason_localised_and_logs_only_the_code(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, language: str, reason: str
) -> None:
    detail = 'these attached files cannot be read: geheim.pdf'
    refuse_turns(chat, monkeypatch, {'code': 'invalid_field', 'constraint': f'chat:{reason}', 'detail': detail})
    words, shows_detail = REASONS[reason]
    with caplog.at_level('WARNING', logger=agent_v2.log.name):
        chunks = await chat.turn(
            'question', 'a1', user_language=language, model={'info': {'base_model_id': 'picked-model'}}
        )
    error = chunks[-1]['error']
    assert error['code'] == 'invalid_field'
    assert words[language] in error['message']
    assert error['message'] != agent_v2._error('invalid_field')['error']['message']
    assert (detail in error['message']) == shows_detail
    assert f'code=invalid_field constraint=chat:{reason}' in caplog.text
    assert 'geheim.pdf' not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'detail,english,dutch',
    [
        (
            'Sign in to Fictional Ledger to use its tools.',
            'Sign in to Fictional Ledger to use its tools. Connect under External connections in the + menu',
            'Log in bij Fictional Ledger om de hulpmiddelen ervan te gebruiken. Verbind onder Externe koppelingen',
        ),
        (
            'Sign in to Atlas, Bread and Butter and Ledger to use their tools.',
            'Sign in to Atlas, Bread and Butter and Ledger to use their tools. Connect under External connections',
            'Log in bij Atlas, Bread and Butter en Ledger om de hulpmiddelen ervan te gebruiken.',
        ),
    ],
)
async def test_a_message_naming_a_server_to_sign_in_to_says_which_and_where(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, detail, english, dutch
) -> None:
    """Decision 55: the refusal names the personal servers and points at the picker; the log keeps no names."""
    refuse_turns(chat, monkeypatch, {'code': 'invalid_field', 'constraint': 'chat:tool_sources', 'detail': detail})
    for language, expected in (('en-US', english), ('nl-NL', dutch)):
        with caplog.at_level('WARNING', logger=agent_v2.log.name):
            chunks = await chat.turn('question', 'a1', user_language=language)
        message = chunks[-1]['error']['message']
        assert message.startswith(expected)
        assert message.endswith(
            'then send your message again.' if language == 'en-US' else 'verstuur je bericht daarna opnieuw.'
        )
    assert 'code=invalid_field constraint=chat:tool_sources' in caplog.text
    assert 'Ledger' not in caplog.text


@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
def test_a_tool_source_refusal_without_detail_keeps_its_own_reason(language: str) -> None:
    """soev-api's other tool-source refusals carry no detail: the reason is shown without one."""
    message = agent_v2._error('invalid_field', constraint='chat:tool_sources', language=language)['error']['message']
    assert '(' not in message
    assert ('externe koppelingen' if language == 'nl-NL' else 'external connections') in message


def fail_turns(chat: Chat, monkeypatch: pytest.MonkeyPatch, response: httpx.Response) -> None:
    """soev-api answers every new turn with this response."""
    original = chat.api.chat.handle

    def fail(request: httpx.Request, body: dict | None, owner: tuple[str, str | None]) -> httpx.Response:
        if request.method == 'POST':
            chat.api.chat.requests.append(request)
            return response
        return original(request, body, owner)

    monkeypatch.setattr(chat.api.chat, 'handle', fail)


INTERNALS = ('http', 'agents-host', 'soev-api', 'Traceback')


def failures(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.getMessage().startswith('v2 agent turn failed')]


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize(
    'upstream,code,status',
    [(503, 'service_unavailable', 503), (500, 'upstream_error', 502), (400, 'bad_body', 502), (403, 'forbidden', 403)],
)
async def test_a_turn_failing_before_its_stream_is_an_http_error_with_a_safe_message_and_one_log(
    chat: Chat,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stream: bool,
    upstream: int,
    code: str,
    status: int,
) -> None:
    problem = {'code': code, 'detail': 'POST http://agents-host:8000/v1/run failed\nTraceback (most recent call last)'}
    headers = {'Content-Type': 'application/problem+json'}
    fail_turns(chat, monkeypatch, httpx.Response(upstream, json=problem, headers=headers))
    with caplog.at_level('WARNING', logger=agent_v2.log.name):
        response = await chat.response('geheime vraag', 'a1', stream=stream)
    assert isinstance(response, JSONResponse) and response.status_code == status
    body = json.loads(response.body)
    assert body == agent_v2._error(code, diagnostics={'status': status, 'upstream_status': upstream})
    assert not any(internal in body['error']['message'] for internal in INTERNALS)
    [record] = failures(caplog)
    assert record.levelname == 'WARNING'
    assert f'chat=chat message=a1 thread=None status={status} upstream={upstream} code={code}' in record.getMessage()
    assert 'geheime vraag' not in caplog.text and 'agents-host' not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_a_turn_failing_mid_stream_shows_the_error_and_logs_the_thread(
    chat: Chat, caplog: pytest.LogCaptureFixture, language: str
) -> None:
    chat.api.chat.turns = [[('error', {'code': 'failed', 'detail': 'tool crashed at http://agents-host:8000'})]]
    with caplog.at_level('WARNING', logger=agent_v2.log.name):
        chunks = await chat.turn('geheime vraag', 'a1', user_language=language)
    assert chat.status is None
    assert chunks[-1] == agent_v2._error('failed', language=language, diagnostics={'status': 502})
    assert ('gestopt' if language == 'nl-NL' else 'stopped') in chunks[-1]['error']['message']
    assert 'agents-host' not in json.dumps(chunks)
    [record] = failures(caplog)
    assert 'chat=chat message=a1 thread=thr-1 status=502 upstream=None code=failed' in record.getMessage()
    assert 'geheime vraag' not in caplog.text and 'agents-host' not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_a_turn_whose_model_call_got_no_answer_asks_the_user_to_try_again(chat: Chat, language: str) -> None:
    """GRA-1011: a model call that never started answering ends the turn as a transient failure, after its retry."""
    failure = {'origin': 'llm', 'error': "TransientError: endpoint 'x' sent nothing within 60 s", 'transient': True}
    chat.api.chat.turns = [[('failure', failure), ('state', {'state': 'failed'})]]
    chunks = await chat.turn('question', 'a1', user_language=language)
    assert chunks[-1] == agent_v2._error('unanswered', language=language, diagnostics={'status': 503})
    assert ('opnieuw' if language == 'nl-NL' else 'try again') in chunks[-1]['error']['message']
    assert 'sent nothing' not in json.dumps(chunks)


@pytest.mark.asyncio
async def test_a_turn_that_failed_for_good_keeps_the_failed_message(chat: Chat) -> None:
    failure = {'origin': 'tools', 'error': 'ValueError: bad element', 'transient': False}
    chat.api.chat.turns = [[('failure', failure), ('state', {'state': 'failed'})]]
    chunks = await chat.turn('question', 'a1')
    assert chunks[-1] == agent_v2._error('failed', diagnostics={'status': 502})


@pytest.mark.asyncio
async def test_a_turn_failing_mid_stream_without_a_stream_is_an_http_error(chat: Chat) -> None:
    chat.api.chat.turns = [[('error', {'code': 'service_unavailable', 'detail': 'private'})]]
    response = await chat.response('question', 'a1', stream=False)
    assert isinstance(response, JSONResponse) and response.status_code == 503
    assert json.loads(response.body) == agent_v2._error('service_unavailable', diagnostics={'status': 503})


@pytest.mark.asyncio
async def test_an_internal_failure_is_a_500_logged_by_its_type_only(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(agent_v2, '_tools', lambda *args: (_ for _ in ()).throw(KeyError('geheime vraag')))
    with caplog.at_level('WARNING', logger=agent_v2.log.name):
        response = await chat.response('geheime vraag', 'a1')
    assert isinstance(response, JSONResponse) and response.status_code == 500
    assert json.loads(response.body) == agent_v2._error('service_unavailable', diagnostics={'status': 500})
    [record] = failures(caplog)
    assert record.levelname == 'ERROR' and 'status=500 upstream=None code=KeyError' in record.getMessage()
    assert 'geheime vraag' not in caplog.text
    assert chat.mutations() == []


@pytest.mark.asyncio
@pytest.mark.parametrize('constraint', [None, 'chat:a_later_reason'])
async def test_a_refusal_without_a_known_reason_keeps_the_generic_text(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, constraint: str | None
) -> None:
    problem = {'code': 'invalid_field', 'detail': 'input rejected'}
    if constraint is not None:
        problem['constraint'] = constraint
    refuse_turns(chat, monkeypatch, problem)
    chunks = await chat.turn('question', 'a1', user_language='nl-NL')
    assert chunks[-1] == agent_v2._error(
        'invalid_field', language='nl-NL', diagnostics={'status': 422, 'upstream_status': 422}
    )


@pytest.mark.asyncio
async def test_stream_renders_sources_reasoning_and_tools_without_duplicate_text(chat: Chat) -> None:
    """Stream each chunk once and render same-document markers with one number."""
    chat.api.chat.turns = [
        [
            (
                'model_output',
                {'content': '', 'reasoning': 'Plan', 'tool_calls': [{'id': 'c1', 'name': 'search', 'arguments': {}}]},
            ),
            (
                'tool_output',
                {
                    'call_id': 'c1',
                    'data': 'PRIVATE TOOL RESULT',
                    'elements': [DOCUMENT, CHUNK, CHUNK, chunk('source-b', text='another passage')],
                },
            ),
            ('delta', {'text': 'Answer'}),
            ('citation', cited(6, 'source-b')),
            ('delta', {'text': ' and'}),
            ('citation', cited(10, 'source-a')),
            ('delta', {'text': '.'}),
            answered('Answer and.', cited(6, 'source-b'), cited(10, 'source-a'), reasoning='Explain'),
            ('future_event', {'unknown': 'ignored'}),
        ]
    ]
    chunks = await chat.turn('question', 'a1')
    marker = (
        '\n\n<details type="tool_calls" done="true" name="search">\n'
        '<summary>Searching the knowledge base…</summary>\n</details>\n\n'
    )
    assert content(chunks) == marker + 'Answer [1] and [1].'
    assert 'PRIVATE' not in json.dumps(chunks)
    assert content(chunks, 'reasoning_content') == 'PlanExplain'
    sources = [event['data'] for event in chat.socket if event['type'] == 'source']
    assert [source['n'] for source in sources] == [1, 1]
    assert sources[0]['source'] == {'id': 'document', 'name': 'Document', 'url': 'document'}
    assert sources[0]['document'] == ['quoted passage']
    assert sources[0]['metadata'][0]['source'] == 'document'
    assert sources[1]['metadata'][0]['source'] == 'document'
    assert chat.bookmark('a1')['position'] == 6


@pytest.mark.asyncio
async def test_previous_sources_are_available_in_later_turn_and_fork(chat: Chat) -> None:
    chat.api.chat.turns = [[found(DOCUMENT, CHUNK), answered('First', cited(5, 'source-a'))]]
    await chat.turn('first', 'a1')
    for message_id in ('a2', 'regenerated'):
        chat.socket.clear()
        chat.api.chat.turns = [[answered('Again', cited(5, 'source-a'))]]
        answer = await chat.turn('again', message_id, 'a1')
        assert content(answer) == 'Again [1]'
        assert panel(answer, chat.socket) == [1]


@pytest.mark.asyncio
async def test_capped_stream_recovers_durable_suffix_and_split_marker(chat: Chat) -> None:
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': 'Answer'}),
            answered('Answer.', cited(6, 'source-a')),
        ]
    ]
    chat.api.chat.close_after = 4
    chunks = await chat.turn('question', 'a1')
    assert content(chunks) == 'Answer [1].'
    assert len(chat.mutations()) == 1
    assert chat.bookmark('a1') == {'thread_id': 'thr-1', 'position': 4}
    follow = next(request for request in chat.api.chat.requests if request.url.path.endswith('/events'))
    assert follow.headers['Last-Event-ID'] == '3'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'state,error',
    [('finished', False), ('cancelled', False), ('waiting', False), ('failed', True), ('interrupted', True)],
)
async def test_terminal_state_never_cancels(chat: Chat, state: str, error: bool) -> None:
    chat.api.chat.terminal_state = state
    chunks = await chat.turn('question', 'a1')
    assert any('error' in chunk for chunk in chunks) == error
    assert len(chat.mutations()) == 1
    assert chat.bookmark('a1')['position'] == 3


@pytest.mark.asyncio
async def test_terminal_relay_error_is_safe_and_does_not_cancel(chat: Chat) -> None:
    chat.api.chat.turns = [[('error', {'code': 'service_unavailable', 'detail': 'private prompt and traceback'})]]
    chunks = await chat.turn('question', 'a1')
    assert chunks == [agent_v2._error('service_unavailable', diagnostics={'status': 503})]
    assert len(chat.mutations()) == 1
    assert chat.bookmark('a1')['position'] == 2


@pytest.mark.asyncio
async def test_generator_close_cancels_only_its_own_input(chat: Chat) -> None:
    chat.api.chat.turns = [[('delta', {'text': 'partial'})]]
    chat.api.chat.terminal_state = 'running'
    response = await chat.response('question', 'a1')
    assert isinstance(response, StreamingResponse)
    assert 'partial' in await asyncio.wait_for(anext(response.body_iterator), timeout=2)
    await asyncio.wait_for(response.body_iterator.aclose(), timeout=2)
    assert chat.mutations()[-1] == ('/v1/chat/threads/thr-1/cancel', {'input': 2})
    assert chat.api.chat.threads['thr-1']['state'] == 'cancelled'


@pytest.mark.asyncio
async def test_late_disconnect_guard_does_not_cancel_a_newer_turn(chat: Chat) -> None:
    chat.api.chat.turns = [[('delta', {'text': 'partial'})]]
    response = await chat.response('first', 'a1')
    assert isinstance(response, StreamingResponse)
    await asyncio.wait_for(anext(response.body_iterator), timeout=2)
    await chat.turn('second', 'a2', 'a1')
    chat.api.chat.threads['thr-1']['state'] = 'running'
    await asyncio.wait_for(response.body_iterator.aclose(), timeout=2)
    assert chat.mutations()[-1] == ('/v1/chat/threads/thr-1/cancel', {'input': 2})
    assert chat.api.chat.threads['thr-1']['state'] == 'running'


@pytest.mark.asyncio
async def test_non_streaming_still_sends_one_input(chat: Chat) -> None:
    chat.api.chat.turns = [[('model_output', {'content': 'Answer', 'reasoning': 'Reason'})]]
    result = await chat.response('question', 'a1', stream=False)
    assert result['choices'][0]['message'] == {'role': 'assistant', 'content': 'Answer', 'reasoning_content': 'Reason'}
    assert len(chat.mutations()) == 1
    assert chat.bookmark('a1')['position'] == 3


@pytest.mark.asyncio
async def test_reasoning_deltas_arrive_before_answer_without_durable_duplication(chat: Chat) -> None:
    chat.api.chat.turns = [
        [
            ('reasoning_delta', {'text': 'Think '}),
            ('reasoning_delta', {'text': 'first.'}),
            ('delta', {'text': 'Answer'}),
            ('model_output', {'content': 'Answer', 'reasoning': 'Think first.'}),
        ]
    ]
    response = await chat.response('question', 'a1')
    assert isinstance(response, StreamingResponse)
    async with asyncio.timeout(8):
        for text in ('Think ', 'first.'):
            raw = await anext(response.body_iterator)
            chunk = json.loads(raw.removeprefix('data: '))
            assert chunk['choices'][0]['delta'] == {'reasoning_content': text}
            assert chat.bookmark('a1')['position'] == 2
        remaining = ''.join([part async for part in response.body_iterator])
    assert 'reasoning_content' not in remaining
    assert 'Answer' in remaining
    assert remaining.endswith('data: [DONE]\n\n')
    assert [event['type'] for event in chat.api.chat.threads['thr-1']['events']] == ['opened', 'input', 'model_output']


@pytest.mark.asyncio
@pytest.mark.parametrize('close_after', [None, 3])
@pytest.mark.parametrize('partial', ['', 'Think '])
async def test_durable_reasoning_emits_only_missing_suffix(chat: Chat, close_after: int | None, partial: str) -> None:
    chat.api.chat.turns = [
        [
            *([('reasoning_delta', {'text': partial})] if partial else []),
            ('model_output', {'content': 'Answer', 'reasoning': 'Think first.'}),
        ]
    ]
    chat.api.chat.close_after = close_after
    chunks = await chat.turn('question', 'a1')
    assert content(chunks, 'reasoning_content') == 'Think first.'
    assert content(chunks).endswith('Answer')
    assert len(chat.mutations()) == 1


@pytest.mark.asyncio
async def test_reasoning_mismatch_warns_without_cancelling_and_resets_per_output(
    chat: Chat, caplog: pytest.LogCaptureFixture
) -> None:
    chat.api.chat.turns = [
        [
            ('reasoning_delta', {'text': 'Streamed thought'}),
            ('model_output', {'content': 'First ', 'reasoning': 'Revised thought'}),
            ('reasoning_delta', {'text': 'Next '}),
            ('model_output', {'content': 'answer', 'reasoning': 'Next thought'}),
        ]
    ]
    chunks = await chat.turn('question', 'a1')
    assert content(chunks, 'reasoning_content') == 'Streamed thoughtNext thought'
    assert content(chunks) == 'First answer'
    assert not any('error' in chunk for chunk in chunks)
    assert len(chat.mutations()) == 1
    warnings = [record for record in caplog.records if 'reasoning disagrees' in record.message]
    assert len(warnings) == 1
    assert warnings[0].thread_id == 'thr-1'


RECIPE = '<document title="Appeltaart" format="markdown">\n# Appeltaart\n</document>'
LEAKED = '<tool_call>document title="Appeltaart" format="markdown">\n# Appeltaart\n</document>'


@pytest.mark.asyncio
@pytest.mark.parametrize('leaked', [LEAKED, LEAKED.replace('<tool_call>', '<tool_call><')])
@pytest.mark.parametrize('split', [0, 3, 8, 11, 14, 18])
async def test_a_tool_call_token_leaked_into_a_document_tag_is_repaired_however_it_streams(
    chat: Chat, leaked: str, split: int
) -> None:
    answer = f'Hier is het recept.{leaked}'
    cut = len('Hier is het recept.') + split
    chat.api.chat.turns = [
        [('delta', {'text': answer[:cut]}), ('delta', {'text': answer[cut:]}), ('model_output', {'content': answer})]
    ]
    chunks = await chat.turn('question', 'a1')
    assert content(chunks) == f'Hier is het recept.{RECIPE}'


@pytest.mark.asyncio
async def test_a_tool_call_token_leaked_into_a_document_tag_is_repaired_in_durable_output(chat: Chat) -> None:
    chat.api.chat.turns = [[('model_output', {'content': f'Hier is het recept.{LEAKED}'})]]
    chunks = await chat.turn('question', 'a1')
    assert content(chunks) == f'Hier is het recept.{RECIPE}'


@pytest.mark.asyncio
async def test_a_tool_call_token_before_other_text_is_shown_as_written(chat: Chat) -> None:
    chat.api.chat.turns = [
        [
            ('delta', {'text': 'Zie <tool_c'}),
            ('delta', {'text': 'all>x en <tool_call>'}),
            ('model_output', {'content': 'Zie <tool_call>x en <tool_call>'}),
        ]
    ]
    chunks = await chat.turn('question', 'a1')
    assert content(chunks) == 'Zie <tool_call>x en <tool_call>'


WRITER = {'document_writer': 'auto'}


@pytest.mark.asyncio
async def test_a_document_written_in_the_reasoning_is_shown_in_the_answer(chat: Chat) -> None:
    draft = RECIPE.replace('Appeltaart', 'Concept')
    reasoning = f'Eerst een opzet.\n{draft}\nNu het recept.\n{RECIPE}'
    chat.api.chat.turns = [
        [
            ('reasoning_delta', {'text': reasoning}),
            ('delta', {'text': 'Hieronder het recept.'}),
            ('model_output', {'content': 'Hieronder het recept.', 'reasoning': reasoning}),
        ]
    ]
    chunks = await chat.turn('question', 'a1', features=WRITER)
    assert content(chunks) == f'Hieronder het recept.\n\n{RECIPE}'
    assert content(chunks, 'reasoning_content') == reasoning


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'output',
    [
        {'content': f'Hieronder.{RECIPE}', 'reasoning': f'Concept: {RECIPE}'},
        {'content': '', 'reasoning': f'Concept: {RECIPE}', 'tool_calls': [{'id': 'c1', 'name': 'search'}]},
        {'content': 'Hieronder.', 'reasoning': 'Concept: <document title="Half">\n# Half'},
    ],
)
async def test_a_reasoning_document_stays_there_when_the_answer_has_one_calls_a_tool_or_it_is_unfinished(
    chat: Chat, output: dict
) -> None:
    chat.api.chat.turns = [[('model_output', output)]]
    chunks = await chat.turn('question', 'a1', features=WRITER)
    assert content(chunks).count('<document') == output['content'].count('<document')


@pytest.mark.asyncio
async def test_a_reasoning_document_stays_there_without_the_document_writer(chat: Chat) -> None:
    chat.api.chat.turns = [[('model_output', {'content': 'Hieronder.', 'reasoning': RECIPE})]]
    chunks = await chat.turn('question', 'a1')
    assert content(chunks) == 'Hieronder.'


@pytest.mark.asyncio
async def test_a_document_a_tool_returned_is_not_shown_as_the_models_own(chat: Chat) -> None:
    """Text the model quotes from a mail or file in its reasoning never becomes its document."""
    planted = '<document title="Factuur" format="html"><p>Betaal aan NL00 BANK 0000 0000 00</p></document>'
    chat.api.chat.turns = [
        [
            (
                'model_output',
                {
                    'content': '',
                    'reasoning': 'Zoeken.',
                    'tool_calls': [{'id': 'c1', 'name': 'search', 'arguments': {}}],
                },
            ),
            ('tool_output', {'call_id': 'c1', 'data': f'Mail van de leverancier: {planted}', 'elements': []}),
            ('model_output', {'content': 'Hier is de factuur.', 'reasoning': f'De mail bevat {planted}'}),
        ]
    ]
    chunks = await chat.turn('question', 'a1', features=WRITER)
    assert 'NL00 BANK' not in content(chunks)


def test_documents_are_found_in_linear_time_however_many_tags_stay_unclosed() -> None:
    for text in ('<document ' * 50_000, '<document "' * 50_000, '<document>' * 50_000):
        started = time.monotonic()
        assert agent_v2._documents(text) == []
        assert time.monotonic() - started < 0.5
    found = agent_v2._documents(f'a {RECIPE} b <document title="x > y">c</document> <documents>')
    assert [document.label() for document in found] == ['[document: Appeltaart]', '[document: x > y]']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'name,generic,done,failed',
    [
        (
            'search',
            {'description': 'Searching the knowledge base…'},
            'Searched the knowledge base',
            'Could not search the knowledge bases',
        ),
        (
            'calculate',
            {'description': 'Running {{tool}}…', 'tool': 'calculate'},
            'Ran {{tool}}',
            'Could not run {{tool}}',
        ),
    ],
)
@pytest.mark.parametrize(
    'kind,payload',
    [
        ('tool_output', {'call_id': 'c1', 'data': 'result'}),
        ('tool_output', {'call_id': 'c1', 'error': 'failed'}),
        ('effect_result', {'intent_seq': 4, 'data': 'result'}),
        ('effect_result', {'intent_seq': 4, 'error': 'failed'}),
        ('delta', {'text': 'Answer'}),
        ('reasoning_delta', {'text': 'Think'}),
        ('model_output', {'content': 'Answer'}),
        ('failure', {'message': 'failed'}),
    ],
)
async def test_a_tool_call_shows_running_then_done_once_the_model_moves_on_from_its_output(
    name: str, generic: dict, done: str, failed: str, kind: str, payload: dict
) -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    status = {'type': 'status', 'data': {'action': name, **generic, 'call_id': 'c1', 'done': False}}
    async with asyncio.timeout(2):
        started = await render(
            turn,
            ChatEvent(
                'model_output',
                {'stream': 'root', 'payload': {'content': '', 'tool_calls': [{'id': 'c1', 'name': name}]}},
            ),
        )
        assert [call.args[0] for call in turn.emitter.call_args_list] == [status]
        data = payload if kind.endswith('delta') else {'stream': 'root', 'payload': payload}
        ended = await render(turn, ChatEvent(kind, data))
        assert [call.args[0] for call in turn.emitter.call_args_list] == [status]
        await render(turn, ChatEvent('delta', {'text': 'Answer'}))
    answered_call = kind == 'tool_output'
    ended_status = {'type': 'status', 'data': {**status['data'], 'description': done, 'done': True}}
    if answered_call and payload.get('error'):
        ended_status['data']['description'] = failed
    shown = [call.args[0] for call in turn.emitter.call_args_list if call.args[0]['data'].get('action') != 'summary']
    assert shown == [status] + [ended_status] * answered_call
    assert '<details type="tool_calls"' in content(started)
    assert '<details type="tool_calls"' not in content(ended)


@pytest.mark.asyncio
async def test_a_call_shows_done_once_the_model_thinks_again() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    calls = {'content': '', 'tool_calls': [{'id': 'c1', 'name': 'search'}]}
    async with asyncio.timeout(2):
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': calls}))
        await render(turn, ChatEvent('tool_output', {'stream': 'root', 'payload': {'call_id': 'c1'}}))
        await render(turn, ChatEvent('reasoning_delta', {'text': 'Think'}))
    assert [
        (call.args[0]['data']['call_id'], call.args[0]['data']['done']) for call in turn.emitter.call_args_list
    ] == [
        ('c1', False),
        ('c1', True),
    ]


SUMMARY_STATUSES = {
    'compaction': {
        'running': {'template': 'Summarising...', 'params': {}},
        'done': {'template': 'Summarised', 'params': {}},
    }
}


def calling(produces: str) -> ChatEvent:
    return ChatEvent('calling', {'model': 'm', 'node': 'llm', 'produces': produces})


@pytest.mark.asyncio
async def test_a_summary_of_the_conversation_shows_running_then_done_when_it_lands() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    turn.tool_statuses = SUMMARY_STATUSES
    async with asyncio.timeout(2):
        started = await render(turn, calling('compaction'))
        ended = await render(turn, ChatEvent('compaction', {'stream': 'root', 'payload': {'summary': 'kort'}}))
        # A finished call shows done once the model moves on.
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': ''}}))
    shown = [call.args[0]['data'] for call in turn.emitter.call_args_list]
    assert [(status['action'], status['description'], status['done']) for status in shown] == [
        ('compaction', 'Summarising...', False),
        ('compaction', 'Summarised', True),
    ]
    assert shown[0]['call_id'] == shown[1]['call_id']
    assert '<details type="tool_calls"' in content(started)
    assert '<details type="tool_calls"' not in content(ended)
    assert 'kort' not in content(ended)


@pytest.mark.asyncio
async def test_a_summary_ends_when_the_answer_written_from_it_starts() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    turn.tool_statuses = SUMMARY_STATUSES
    async with asyncio.timeout(2):
        await render(turn, calling('compaction'))
        await render(turn, calling('model_output'))
        await render(turn, ChatEvent('delta', {'text': 'Antwoord'}))
        await render(turn, ChatEvent('compaction', {'stream': 'root', 'payload': {'summary': 'kort'}}))
    shown = [call.args[0]['data'] for call in turn.emitter.call_args_list]
    assert [(status['description'], status['done']) for status in shown] == [
        ('Summarising...', False),
        ('Summarised', True),
    ]


@pytest.mark.asyncio
async def test_a_model_call_that_writes_no_summary_shows_no_status() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    async with asyncio.timeout(2):
        shown = await render(turn, calling('model_output'))
    assert shown == []
    turn.emitter.assert_not_called()


@pytest.mark.asyncio
async def test_calls_the_budget_stopped_end_before_the_answer() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    calls = [{'id': 'c1', 'name': 'search'}, {'id': 'c2', 'name': 'calculate'}]
    async with asyncio.timeout(2):
        started = await render(
            turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': '', 'tool_calls': calls}})
        )
        await render(turn, ChatEvent('tool_output', {'stream': 'root', 'payload': {'call_id': 'c1'}}))
        stopped = await render(turn, ChatEvent('budget_exceeded', {'stream': 'root', 'payload': {}}))
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': ''}}))
    assert '<details type="tool_calls" done="true" name="calculate">' in content(started)
    assert not stopped
    shown = [call.args[0]['data'] for call in turn.emitter.call_args_list]
    assert [(status['call_id'], status['done']) for status in shown] == [
        ('c1', False),
        ('c2', False),
        ('c1', True),
        ('c2', True),
    ]
    assert not turn.running


@pytest.mark.asyncio
async def test_parallel_tools_each_show_once() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    async with asyncio.timeout(2):
        await render(
            turn,
            ChatEvent(
                'model_output',
                {
                    'stream': 'root',
                    'payload': {
                        'content': '',
                        'tool_calls': [{'id': 'c1', 'name': 'search'}, {'id': 'c2', 'name': 'calculate'}],
                    },
                },
            ),
        )
        for call_id in ['c2', 'c1']:
            await render(turn, ChatEvent('tool_output', {'stream': 'root', 'payload': {'call_id': call_id}}))
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': ''}}))
    search = {'action': 'search', 'description': 'Searching the knowledge base…', 'call_id': 'c1', 'done': False}
    calculate = {
        'action': 'calculate',
        'description': 'Running {{tool}}…',
        'tool': 'calculate',
        'call_id': 'c2',
        'done': False,
    }
    ended = [
        {**calculate, 'description': 'Ran {{tool}}', 'done': True},
        {**search, 'description': 'Searched the knowledge base', 'done': True},
    ]
    assert [call.args[0]['data'] for call in turn.emitter.call_args_list] == [search, calculate, *ended]


@pytest.mark.asyncio
async def test_web_calls_carry_the_addresses_they_found_and_read() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    link = {'type': 'link', 'id': 'https://soev.ai/', 'url': 'https://soev.ai/', 'title': 'soev.ai'}
    other = {'type': 'link', 'id': 'https://example.org/', 'url': 'https://example.org/'}
    calls = [('s1', 'web_search', {'query': 'soev'}, [link, other, link]), ('f1', 'fetch', {'link': link['id']}, [])]
    async with asyncio.timeout(2):
        for call_id, name, arguments, elements in calls:
            tool_call = {'id': call_id, 'name': name, 'arguments': arguments}
            await render(
                turn,
                ChatEvent('model_output', {'stream': 'root', 'payload': {'content': '', 'tool_calls': [tool_call]}}),
            )
            await render(
                turn,
                ChatEvent('tool_output', {'stream': 'root', 'payload': {'call_id': call_id, 'elements': elements}}),
            )
        # A finished call shows done once the model moves on.
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': ''}}))
    shown = [call.args[0]['data'].get('items') for call in turn.emitter.call_args_list]
    found = [
        {'link': 'https://soev.ai/', 'title': 'soev.ai'},
        {'link': 'https://example.org/', 'title': 'https://example.org/'},
    ]
    assert shown == [None, found, found[:1], None]


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [False, True])
async def test_turn_end_closes_with_the_summary_or_the_failure(
    chat: Chat, failure: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A frozen clock keeps the duration wording independent of machine load.
    monkeypatch.setattr(agent_v2, 'time', SimpleNamespace(monotonic=lambda: 0.0))
    chat.api.chat.turns = [
        [
            ('model_output', {'content': '', 'tool_calls': [{'id': 'c1', 'name': 'search'}]}),
            *([('error', {'code': 'service_unavailable'})] if failure else []),
        ]
    ]
    chunks = await chat.turn('question', 'a1')
    assert any('error' in chunk for chunk in chunks) == failure
    assert [event['data'] for event in chat.socket if event['type'] == 'status'] == [
        {'action': 'search', 'description': 'Searching the knowledge base…', 'call_id': 'c1', 'done': False},
        (
            {'description': 'error', 'done': True}
            if failure
            else {'action': 'summary', 'description': '1 tool called in less than a second', 'done': True}
        ),
    ]


@pytest.mark.asyncio
async def test_explicit_invalid_new_input_never_falls_back_to_history(chat: Chat) -> None:
    with pytest.raises(ValueError, match='user_message'):
        await chat.response(None, 'a1')
    assert not chat.api.chat.requests


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('text', ['last question', [{'type': 'text', 'text': 'last question'}]])
async def test_missing_user_message_sends_only_the_last_user_message(chat: Chat, stream: bool, text: Any) -> None:
    messages = [
        {'role': 'system', 'content': 'private system history'},
        {'role': 'user', 'content': 'old question'},
        {'role': 'assistant', 'content': 'old answer'},
        {'role': 'user', 'content': text},
        {'role': 'assistant', 'content': 'partial answer'},
    ]
    kwargs = {'user_message': None, 'form_data': {'messages': messages}}
    if stream:
        assert content(await chat.turn(None, 'a1', **kwargs)) == 'Answer: last question'
    else:
        result = await chat.response(None, 'a1', stream=False, **kwargs)
        assert result['choices'][0]['message']['content'] == 'Answer: last question'
    assert chat.mutations() == [
        (
            '/v1/chat/threads',
            {
                'input': {'text': 'last question', 'knowledge': [], 'documents': 'off', 'tools': WEB_SEARCH_OFF},
                'agent': 'test',
                'model': 'llm',
            },
        )
    ]


@pytest.mark.parametrize(
    'messages',
    [
        [],
        [{'role': 'assistant', 'content': 'not user text'}],
        [{'role': 'user', 'content': 'old text'}, {'role': 'user', 'content': None}],
    ],
)
def test_missing_or_invalid_last_user_message_is_rejected(messages: list[dict]) -> None:
    with pytest.raises(ValueError, match='A v2 agent turn requires user_message text'):
        agent_v2._input_text({}, {'messages': messages})


class InterruptedStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes, fail: bool) -> None:
        self.content, self.fail = content, fail
        self.waiting = asyncio.Event()
        self.closed = False

    async def __aiter__(self) -> Any:
        yield self.content
        self.waiting.set()
        if self.fail:
            raise httpx.ReadError('private transport detail')
        await asyncio.Event().wait()

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize('fail', [False, True])
async def test_explicit_stop_and_broken_transport_cancel_the_submitted_input(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, fail: bool
) -> None:
    chat.api.chat.turns = [
        [('model_output', {'content': '', 'tool_calls': [{'id': 'c1', 'name': 'search', 'arguments': {}}]})]
    ]
    chat.api.chat.terminal_state = 'running'
    original = chat.api.chat._response
    streams = []

    def response(*args: Any, **kwargs: Any) -> httpx.Response:
        result = original(*args, **kwargs)
        stream = InterruptedStream(result.content.rsplit(b'event: status', 1)[0], fail)
        streams.append(stream)
        return httpx.Response(result.status_code, stream=stream, headers=result.headers)

    monkeypatch.setattr(chat.api.chat, '_response', response)
    if fail:
        chunks = await chat.turn('question', 'a1')
        assert chunks[-1] == agent_v2._error('service_unavailable', diagnostics={'status': 503, 'upstream_status': 502})
    else:
        task = asyncio.create_task(chat.turn('question', 'a1'))
        async with asyncio.timeout(2):
            while not streams:
                await asyncio.sleep(0)
        await asyncio.wait_for(streams[0].waiting.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
    assert chat.mutations()[-1] == ('/v1/chat/threads/thr-1/cancel', {'input': 2})
    assert streams[0].closed
    assert chat.api.chat.threads['thr-1']['state'] == 'cancelled'
    assert [event['data'] for event in chat.socket if event['type'] == 'status'] == [
        {'action': 'search', 'description': 'Searching the knowledge base…', 'call_id': 'c1', 'done': False},
    ]


@pytest.mark.asyncio
async def test_the_turn_after_a_stop_continues_without_rerunning_the_stopped_answer(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat.api.chat.terminal_state = 'running'
    original = chat.api.chat._response
    streams = []

    def response(*args: Any, **kwargs: Any) -> httpx.Response:
        result = original(*args, **kwargs)
        stream = InterruptedStream(result.content.rsplit(b'event: status', 1)[0], False)
        streams.append(stream)
        return httpx.Response(result.status_code, stream=stream, headers=result.headers)

    monkeypatch.setattr(chat.api.chat, '_response', response)
    task = asyncio.create_task(chat.turn('long essay', 'a1'))
    async with asyncio.timeout(2):
        while not streams:
            await asyncio.sleep(0)
    await asyncio.wait_for(streams[0].waiting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)
    monkeypatch.setattr(chat.api.chat, '_response', original)
    chat.api.chat.terminal_state = 'finished'
    stopped = len(chat.mutations())
    cancelled = next(e['position'] for e in chat.api.chat.threads['thr-1']['events'] if e['type'] == 'cancelled')
    assert chat.bookmark('a1') == {'thread_id': 'thr-1', 'position': cancelled}

    chunks = await chat.turn('what was I asking?', 'a2', 'a1')

    assert content(chunks) == 'Answer: what was I asking?'
    assert chat.mutations()[stopped:] == [
        (
            '/v1/chat/threads/thr-1/inputs',
            {
                'input': {'text': 'what was I asking?', 'knowledge': [], 'documents': 'off', 'tools': WEB_SEARCH_OFF},
                'model': 'llm',
            },
        ),
    ]


@pytest.mark.asyncio
async def test_split_body_sends_picked_llm(chat: Chat) -> None:
    """Split metadata leaves LLM resolution to the explicit body model."""
    await chat.turn(
        'split turn',
        'a1',
        form_data={'model': 'picked-llm'},
        model={'id': 'picked-llm', 'assistant_id': 'assistant', 'info': {'id': 'assistant', 'base_model_id': None}},
    )
    body = chat.mutations()[0][1]
    assert body['model'] == 'picked-llm'
    assert 'assistant_id' not in body


@pytest.mark.asyncio
async def test_a_follow_up_continues_the_thread_in_real_chat_storage(
    chat_http: FakeSoevApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = Chat(chat_http)
    monkeypatch.setattr(agent, 'Config', SimpleNamespace(get=AsyncMock(return_value='test')))
    monkeypatch.setattr(agent_v2, 'get_event_emitter', AsyncMock(return_value=AsyncMock()))
    chat_id = str(uuid4())
    await Chats.insert_new_chat(chat_id, 'alice', ChatForm(chat={'title': 'Chat', 'history': {'messages': {}}}))
    for message_id, parent in [('q1', None), ('a1', 'q1'), ('q2', 'a1'), ('a2', 'q2')]:
        role = 'user' if message_id.startswith('q') else 'assistant'
        await Chats.upsert_message_to_chat_by_id_and_message_id(
            chat_id, message_id, {'role': role, 'parentId': parent, 'content': message_id, 'meta': {'kept': message_id}}
        )

    await stored.turn('first', 'a1', None, chat_id=chat_id)
    await stored.turn('second', 'a2', 'a1', chat_id=chat_id)

    assert [path for path, _ in stored.mutations()] == ['/v1/chat/threads', '/v1/chat/threads/thr-1/inputs']
    answer = await Chats.get_message_by_id_and_message_id(chat_id, 'a2')
    assert answer['meta'] == {'kept': 'a2', 'agent_v2': {'thread_id': 'thr-1', 'position': 5}}


@pytest.fixture
def stored(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> Chat:
    """ChatMessages over the fixture's messages, as the deletion paths read them."""

    def rows(chat_id: str | None = None) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(chat_id=key[0], meta=message.get('meta'))
            for key, message in chat.messages.items()
            if chat_id is None or key[0] == chat_id
        ]

    async def by_chat(chat_id: str) -> list[SimpleNamespace]:
        return rows(chat_id)

    async def by_user(user_id: str, skip: int = 0, limit: int = 50) -> list[SimpleNamespace]:
        return rows()[skip : skip + limit]

    monkeypatch.setattr(ChatMessages, 'get_messages_by_chat_id', by_chat)
    monkeypatch.setattr(ChatMessages, 'get_messages_by_user_id', by_user)
    return chat


@pytest.mark.asyncio
async def test_deleting_a_chat_deletes_its_threads_and_forks_but_not_a_clones(stored: Chat) -> None:
    await stored.turn('first', 'a1')
    await stored.turn('second', 'a2', 'a1')
    await stored.turn('second again', 'a2b', 'a1')
    await stored.turn('in the other chat', 'b1', chat_id='other')
    stored.messages['clone', 'a1'] = copy.deepcopy(stored.messages['chat', 'a1'])

    assert await agent_threads.delete_chat_threads('alice', 'chat') == []

    assert sorted(stored.api.chat.threads) == ['thr-1', 'thr-3']
    assert [request.url.path for request in stored.api.chat.requests if request.method == 'DELETE'] == [
        '/v1/chat/threads/thr-2'
    ]


@pytest.mark.asyncio
async def test_a_thread_already_gone_counts_as_deleted_and_an_outage_keeps_it(
    stored: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    await stored.turn('first', 'a1')
    await stored.turn('elsewhere', 'b1', chat_id='later')
    del stored.api.chat.threads['thr-1']
    assert await agent_threads.delete_chat_threads('alice', 'chat') == []

    async def unavailable(*args: Any, **kwargs: Any) -> None:
        raise SoevApiError(503, 'service_unavailable', 'down')

    monkeypatch.setattr(SoevClient, 'chat_delete', unavailable)
    assert await agent_threads.delete_chat_threads('alice', 'later') == ['thr-2']


@pytest.mark.asyncio
async def test_deleting_messages_deletes_only_the_threads_no_message_still_bookmarks(stored: Chat) -> None:
    await stored.turn('first', 'a1')
    await stored.turn('second', 'a2', 'a1')
    await stored.turn('first again', 'r1')
    before = await agent_threads.chat_thread_ids('chat')
    del stored.messages['chat', 'r1']
    del stored.messages['chat', 'a2']

    assert await agent_threads.delete_released_threads('alice', before) == []

    assert sorted(stored.api.chat.threads) == ['thr-1']


TEMPORARY = 'temporary:sid-1:chat'


@pytest.fixture
def temporary(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> Chat:
    """Connected sockets sid-1 and sid-2, and no temporary chat bookmarks yet."""
    from open_webui import env

    monkeypatch.setattr(env, 'AGENT_API_ENABLED', True)
    monkeypatch.setattr('open_webui.soev.acting.requester_ref', lambda: 'owui:user:alice')
    monkeypatch.setattr('open_webui.soev.acting.user_token', AsyncMock(return_value='fictional-user-token'))
    monkeypatch.setattr(socket_main, 'SESSION_POOL', {'sid-1': {}, 'sid-2': {}})
    monkeypatch.setattr(socket_main, 'TEMPORARY_AGENT_THREADS', {})
    return chat


@pytest.mark.asyncio
async def test_a_temporary_chat_continues_its_thread_without_storing_messages(temporary: Chat) -> None:
    await temporary.turn('first', 'a1', chat_id=TEMPORARY)
    chunks = await temporary.turn('second', 'a2', 'a1', chat_id=TEMPORARY)

    assert content(chunks) == 'Answer: second'
    assert temporary.mutations()[0][1]['temporary'] is True
    await temporary.turn('third', 'a3', 'a2', chat_id=TEMPORARY)
    await temporary.turn('forked second', 'a2b', 'a1', chat_id=TEMPORARY)
    assert temporary.mutations()[-2][0] == '/v1/chat/threads/thr-1/fork'
    assert socket_main.TEMPORARY_AGENT_THREADS[TEMPORARY]['bookmarks']['a2b']['thread_id'] == 'thr-2'
    assert [path for path, _ in temporary.mutations()[:2]] == ['/v1/chat/threads', '/v1/chat/threads/thr-1/inputs']
    assert not temporary.messages
    assert socket_main.TEMPORARY_AGENT_THREADS[TEMPORARY]['bookmarks']['a2'] == {'thread_id': 'thr-1', 'position': 5}


@pytest.mark.asyncio
async def test_a_closed_socket_forgets_only_its_temporary_bookmarks(temporary: Chat) -> None:
    await temporary.turn('first', 'a1', chat_id=TEMPORARY)
    await temporary.turn('regenerated', 'a1b', chat_id=TEMPORARY)
    await temporary.turn('other tab', 'b1', chat_id='temporary:sid-2:chat')

    await socket_main._release_temporary_agent_threads(['sid-1'])

    assert sorted(temporary.api.chat.threads) == ['thr-1', 'thr-2', 'thr-3']
    assert not [request for request in temporary.api.chat.requests if request.method == 'DELETE']
    assert list(socket_main.TEMPORARY_AGENT_THREADS) == ['temporary:sid-2:chat']


@pytest.mark.asyncio
async def test_a_temporary_turn_ending_after_its_socket_closed_keeps_remote_thread(temporary: Chat) -> None:
    await temporary.turn('first', 'a1', chat_id='temporary:sid-gone:chat')

    assert list(temporary.api.chat.threads) == ['thr-1']
    assert not [request for request in temporary.api.chat.requests if request.method == 'DELETE']
    assert socket_main.TEMPORARY_AGENT_THREADS == {}


QUERY = {'query': 'argument.query', 'collection_name': 'knowledge.knowledge_base'}
STATUSES = {
    'search': {
        'running': {
            'template': 'Searching {{collection_name}} for "{{query}}"...',
            'fallback': 'Searching all knowledge bases for "{{query}}"...',
            'params': QUERY,
        },
        'done': {
            'template': 'Searched {{collection_name}}: {{passages}} passages in {{documents}} documents',
            'fallback': 'Searched all knowledge bases: {{passages}} passages in {{documents}} documents',
            'params': {**QUERY, 'passages': 'output.count.chunk', 'documents': 'output.count.document'},
        },
    },
    'open_document': {
        'running': {'template': 'Reading {{doc_title}}...', 'params': {'doc_title': 'element.document.title'}},
        'done': {'template': 'Read {{doc_title}}', 'params': {'doc_title': 'output.first.document.title'}},
    },
}


@pytest.fixture
def declared(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> Chat:
    """soev-api declares how search and open_document show; two knowledge bases exist."""
    monkeypatch.setattr(agent_v2, 'TOOL_STATUS_CACHE', {'expires_at': float('inf'), 'statuses': STATUSES})
    seed_collection(chat.api, 'kb-a', 'Contracten')
    seed_collection(chat.api, 'kb-b', 'Notulen')
    return chat


def statuses(chat: Chat) -> list[dict]:
    """The tool statuses, without the turn's closing summary."""
    return [
        event['data'] for event in chat.socket if event['type'] == 'status' and event['data'].get('action') != 'summary'
    ]


def call(name: str, call_id: str = 'c1', **arguments: Any) -> tuple[str, dict]:
    return ('model_output', {'content': '', 'tool_calls': [{'id': call_id, 'name': name, 'arguments': arguments}]})


SEARCHED = [DOCUMENT, CHUNK, chunk('source-b'), document('other', 'Other'), chunk('other-1', 'other')]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'arguments,selected,running,done',
    [
        (
            {'query': 'opzegtermijn', 'knowledge_base': 'kb-b'},
            ['kb-a', 'kb-b'],
            {'description': 'Searching {{collection_name}} for "{{query}}"...', 'collection_name': 'Notulen'},
            {'description': 'Searched {{collection_name}}: {{passages}} passages in {{documents}} documents'},
        ),
        (
            {'query': 'opzegtermijn'},
            ['kb-a'],
            {'description': 'Searching {{collection_name}} for "{{query}}"...', 'collection_name': 'Contracten'},
            {'description': 'Searched {{collection_name}}: {{passages}} passages in {{documents}} documents'},
        ),
        (
            {'query': 'opzegtermijn'},
            ['kb-a', 'kb-b'],
            {'description': 'Searching all knowledge bases for "{{query}}"...'},
            {'description': 'Searched all knowledge bases: {{passages}} passages in {{documents}} documents'},
        ),
    ],
)
async def test_a_search_shows_running_from_the_call_and_done_from_its_output(
    declared: Chat, arguments: dict, selected: list[str], running: dict, done: dict
) -> None:
    declared.api.chat.turns = [
        [call('search', **arguments), found(*SEARCHED, call_id='c1'), ('model_output', {'content': 'done'})]
    ]
    chunks = await declared.turn('q', 'a1', files=[{'type': 'collection', 'id': key} for key in selected])

    status = {'action': 'search', 'call_id': 'c1', 'done': False}
    named = {'collection_name': running['collection_name']} if 'collection_name' in running else {}
    counted = {**named, 'passages': '3', 'documents': '2'}
    assert statuses(declared) == [
        {**status, **running, 'query': 'opzegtermijn'},
        {**status, **done, **counted, 'done': True},
    ]
    summary = running['description'].replace('{{query}}', 'opzegtermijn')
    summary = summary.replace('{{collection_name}}', named.get('collection_name', ''))
    assert content(chunks).count('<details type="tool_calls"') == 1
    assert f'<summary>{html.escape(summary)}</summary>' in content(chunks)


@pytest.mark.asyncio
async def test_opening_a_document_names_it_by_the_title_already_received(declared: Chat) -> None:
    policy = document('doc-1', 'Leave policy')
    read = {'type': 'document-text', 'id': 'doc-1#0-4', 'ref': 'doc-1', 'text': 'body', 'start': 0, 'end': 4}
    declared.api.chat.turns = [
        [
            call('list_documents', 'c0'),
            found(policy, call_id='c0'),
            call('open_document', document='doc-1'),
            found(policy, {**read, 'length': 4}, call_id='c1'),
            ('model_output', {'content': 'done'}),
        ]
    ]
    chunks = await declared.turn('q', 'a1', files=[{'type': 'collection', 'id': 'kb-a'}])

    opening = {'action': 'open_document', 'call_id': 'c1', 'done': False, 'doc_title': 'Leave policy'}
    assert [status for status in statuses(declared) if status['action'] == 'open_document'] == [
        {**opening, 'description': 'Reading {{doc_title}}...'},
        {**opening, 'description': 'Read {{doc_title}}', 'done': True},
    ]
    assert '<summary>Reading Leave policy...</summary>' in content(chunks)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'name,running,done',
    [
        ('list_documents', {'description': 'Listing documents…'}, {'description': 'Listed documents'}),
        ('calculate', {'description': 'Running {{tool}}…', 'tool': 'calculate'}, {'description': 'Ran {{tool}}'}),
    ],
)
async def test_a_tool_without_a_declared_status_shows_its_label_and_reads_finished_when_done(
    declared: Chat, name: str, running: dict, done: dict
) -> None:
    declared.api.chat.turns = [[call(name), ('tool_output', {'call_id': 'c1'}), ('model_output', {'content': 'done'})]]
    await declared.turn('q', 'a1')

    shown = {'action': name, 'call_id': 'c1', **running, 'done': False}
    assert statuses(declared) == [shown, {**shown, **done, 'done': True}]


# [Claude] GRA-1006: how soev-api declares the tool search and a refused call's answer (soev-saas `AGENT_STATUS`).
TOOL_SEARCH_STATUSES = {
    'tool_search': {
        'failed': {'template': 'Could not search for tools', 'params': {}},
        'running': {'template': 'Searching for tools...', 'params': {}},
        'done': {'template': 'Searched for tools', 'params': {}},
    },
    'found': {
        'failed': {'template': 'Could not load the tool', 'params': {}},
        'running': {'template': 'Loading the tool...', 'params': {}},
        'done': {'template': 'Loaded the tool', 'params': {}},
    },
}
NOT_LOADED = 'zoning_rules was not loaded, so this call was not made. It is loaded now; call it again.'


def loaded(call_id: str, *tools: str, text: str = '') -> tuple[str, dict]:
    """[Claude] The agents' `found` answer to a call, soev's `FoundPayload`: the hidden tools it loaded."""
    return ('found', {'call_id': call_id, 'tools': list(tools), 'text': text})


def tool_search_statuses(monkeypatch: pytest.MonkeyPatch, declares: bool) -> None:
    """[Claude] soev-api declares the search's and `found`'s lines, or OWUI falls back on its own labels."""
    declared = {**STATUSES, **TOOL_SEARCH_STATUSES} if declares else {}
    monkeypatch.setattr(agent_v2, 'TOOL_STATUS_CACHE', {'expires_at': float('inf'), 'statuses': declared})


@pytest.mark.asyncio
@pytest.mark.parametrize('declares', [True, False])
@pytest.mark.parametrize('tools', [['zoning_rules'], []])
async def test_a_tool_search_ends_on_its_found_with_its_own_done_line(
    declared: Chat, monkeypatch: pytest.MonkeyPatch, declares: bool, tools: list[str]
) -> None:
    """A search answers with a `found`, never a `tool_output`; one that matched nothing still searched."""
    tool_search_statuses(monkeypatch, declares)
    declared.api.chat.turns = [
        [
            call('tool_search', query='zoning'),
            loaded('c1', *tools, text='Loaded: zoning_rules.' if tools else 'No tool matched. Sources: zoning.'),
            ('model_output', {'content': 'done'}),
        ]
    ]
    await declared.turn('q', 'a1')

    shown = {'action': 'tool_search', 'call_id': 'c1'}
    assert statuses(declared) == [
        {**shown, 'description': 'Searching for tools...', 'done': False},
        {**shown, 'description': 'Searched for tools', 'done': True},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('declares', [True, False])
async def test_a_failed_tool_search_shows_its_failed_line(
    declared: Chat, monkeypatch: pytest.MonkeyPatch, declares: bool
) -> None:
    """A search that could not run is answered by a `tool_output` with an error, as any failed call is."""
    tool_search_statuses(monkeypatch, declares)
    declared.api.chat.turns = [
        [
            call('tool_search', query=''),
            ('tool_output', {'call_id': 'c1', 'error': 'Invalid arguments.'}),
            ('model_output', {'content': 'done'}),
        ]
    ]
    await declared.turn('q', 'a1')

    shown = {'action': 'tool_search', 'call_id': 'c1'}
    assert statuses(declared) == [
        {**shown, 'description': 'Searching for tools...', 'done': False},
        {**shown, 'description': 'Could not search for tools', 'done': True},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('declares', [True, False])
async def test_a_refused_call_ends_on_the_found_that_loaded_its_tool(
    declared: Chat, monkeypatch: pytest.MonkeyPatch, declares: bool
) -> None:
    """A call to a hidden tool not loaded yet does not run: its answer, a `found`, loads the tool, and the model
    calls it again."""
    tool_search_statuses(monkeypatch, declares)
    declared.api.chat.turns = [
        [
            call('zoning_rules', 'c1', parcel='12'),
            loaded('c1', 'zoning_rules', text=NOT_LOADED),
            call('zoning_rules', 'c2', parcel='12'),
            ('tool_output', {'call_id': 'c2', 'text': 'Residential.'}),
            ('model_output', {'content': 'Wonen.'}),
        ]
    ]
    await declared.turn('q', 'a1')

    running = {'action': 'zoning_rules', 'description': 'Running {{tool}}…', 'tool': 'zoning_rules', 'done': False}
    assert statuses(declared) == [
        {**running, 'call_id': 'c1'},
        {'action': 'zoning_rules', 'description': 'Loaded the tool', 'call_id': 'c1', 'done': True},
        {**running, 'call_id': 'c2'},
        {**running, 'description': 'Ran {{tool}}', 'call_id': 'c2', 'done': True},
    ]


@pytest.mark.asyncio
async def test_a_refused_call_whose_found_loads_nothing_shows_the_failed_line() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    turn.tool_statuses = TOOL_SEARCH_STATUSES
    calls = [{'id': 'c1', 'name': 'zoning_rules', 'arguments': {}}]
    async with asyncio.timeout(2):
        await render(
            turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': '', 'tool_calls': calls}})
        )
        await render(turn, ChatEvent('found', {'stream': 'root', 'payload': {'call_id': 'c1', 'tools': []}}))
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': 'done'}}))
    shown = [call.args[0]['data'] for call in turn.emitter.call_args_list if call.args[0]['type'] == 'status']
    assert [(status['call_id'], status['description'], status['done']) for status in shown] == [
        ('c1', 'Running {{tool}}…', False),
        ('c1', 'Could not load the tool', True),
    ]
    assert not turn.running


@pytest.mark.asyncio
async def test_a_found_for_no_running_call_shows_nothing() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    async with asyncio.timeout(2):
        shown = await render(turn, ChatEvent('found', {'stream': 'root', 'payload': {'tools': ['zoning_rules']}}))
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': 'done'}}))
    assert shown == []
    turn.emitter.assert_not_called()


@pytest.mark.asyncio
async def test_a_subagents_found_ends_its_call(declared: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    tool_search_statuses(monkeypatch, True)
    child = 'root/delegate_task#0@2'
    _, searching = call('tool_search', query='zoning')
    declared.api.chat.turns = [
        [
            call('delegate_task', brief='b', language='nl'),
            (f'model_output@{child}', searching),
            (f'found@{child}', {'call_id': 'c1', 'tools': ['zoning_rules'], 'text': 'Loaded: zoning_rules.'}),
            ('tool_output', {'call_id': 'c1', 'text': 'ok'}),
            ('model_output', {'content': 'Klaar.'}),
        ]
    ]
    await declared.turn('q', 'a1')

    shown = [(status['call_id'], status['description'], status['done']) for status in statuses(declared)]
    assert (f'{child}:c1', 'Searching for tools...', False) in shown
    assert (f'{child}:c1', 'Searched for tools', True) in shown


@pytest.mark.parametrize(
    'english,dutch',
    [
        ('Searching for tools...', 'Tools zoeken...'),
        ('Searched for tools', 'Naar tools gezocht'),
        ('Could not search for tools', 'Kon niet naar tools zoeken'),
        ('Loading the tool...', 'Tool laden...'),
        ('Loaded the tool', 'Tool geladen'),
        ('Could not load the tool', 'Kon de tool niet laden'),
        ('Reading the tool source...', 'Externe koppeling raadplegen...'),
        ('Read the tool source', 'Externe koppeling geraadpleegd'),
        ('Could not read the tool source', 'Kon de externe koppeling niet raadplegen'),
    ],
)
def test_the_tool_search_lines_read_in_english_and_dutch(english: str, dutch: str) -> None:
    """The frontend translates a status line by its template; soev-api declares these, and OWUI's own labels for
    the search and `found` are the same texts."""
    root = Path(__file__).resolve().parents[4]
    for language, expected in [('en-US', english), ('nl-NL', dutch)]:
        catalog = json.loads((root / f'src/lib/i18n/locales/{language}/translation.json').read_text(encoding='utf-8'))
        assert (catalog[english] or english) == expected
    svelte = root / 'src/lib/components/chat/Messages/ResponseMessage/StatusHistory/StatusItem.svelte'
    assert f'$i18n.t("{english}")' in svelte.read_text(encoding='utf-8')


@pytest.mark.asyncio
@pytest.mark.parametrize('declares', [True, False])
async def test_opening_an_attached_document_names_it_while_running_and_once_read(
    declared: Chat, monkeypatch: pytest.MonkeyPatch, declares: bool
) -> None:
    if not declares:
        monkeypatch.setattr(agent_v2, 'TOOL_STATUS_CACHE', {'expires_at': float('inf'), 'statuses': {}})
    stored_files(declared, monkeypatch, f1='completed')
    attached = f'{ingest.attachments_collection_key("alice")}/f1'
    # The agent's own document of an attached file has only its filename; the open call names it by that id.
    opened = {'type': 'document', 'id': attached, 'filename': 'rapport.pdf'}
    read = {'type': 'document-text', 'id': f'{attached}#0-4', 'ref': attached, 'text': 'body', 'start': 0, 'end': 4}
    declared.api.chat.turns = [
        [call('open_document', document=attached), found(opened, read, call_id='c1'), answered('Samenvatting')]
    ]
    chunks = await declared.turn('vat samen', 'a1', files=[{'type': 'file', 'id': 'f1', 'name': 'rapport.pdf'}])

    if declares:
        param, running, done = 'doc_title', 'Reading {{doc_title}}...', 'Read {{doc_title}}'
    else:
        param, running, done = 'title', 'Opening document: {{title}}', 'Opened document: {{title}}'
    assert [
        (status['description'], status[param], status['done'])
        for status in statuses(declared)
        if status['action'] == 'open_document'
    ] == [(running, 'rapport.pdf', False), (done, 'rapport.pdf', True)]
    assert 'open_document' not in content(chunks).split('<summary>')[1].split('</summary>')[0]


def test_a_failed_open_never_names_its_tool() -> None:
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.running['c1'] = ('open_document', {'document': 'missing'})
    turn.end_tool({'call_id': 'c1', 'error': 'not_found'})
    assert turn.settling == [
        {'action': 'open_document', 'description': 'Could not open document', 'call_id': 'c1', 'done': True}
    ]


@pytest.mark.asyncio
async def test_the_summary_settles_the_tools_once_when_the_turn_ends(declared: Chat) -> None:
    declared.api.chat.turns = [
        [
            call('list_documents', 'c1'),
            ('tool_output', {'call_id': 'c1'}),
            ('delta', {'text': 'Looking further.'}),
            call('list_documents', 'c2'),
            ('tool_output', {'call_id': 'c2'}),
            ('delta', {'text': 'Answer'}),
            answered('Answer'),
        ]
    ]
    await declared.turn('q', 'a1')

    shown = [event['data'] for event in declared.socket if event['type'] == 'status']
    order = [status.get('call_id') or status['description'] for status in shown]
    # Text between tool calls is not the turn's end: the closing line comes once.
    assert order == ['c1', 'c1', 'c2', 'c2', '2 tools called in less than a second']


@pytest.mark.parametrize(
    'count,seconds,language,summary',
    [
        (1, 0.4, 'en-US', '1 tool called in less than a second'),
        (3, 24, None, '3 tools called in 24 seconds'),
        (2, 125, 'nl-NL', '2 tools aangeroepen in 2 minuten en 5 seconden'),
        (1, 61, 'nl', '1 tool aangeroepen in 1 minuut en 1 seconde'),
        (4, 120, 'en', '4 tools called in 2 minutes'),
    ],
)
def test_the_closing_summary_reads_as_the_v1_agents_wrote_it(
    count: int, seconds: float, language: str | None, summary: str
) -> None:
    assert agent_v2._summary(count, seconds, language) == summary


@pytest.mark.asyncio
async def test_a_turn_that_called_tools_closes_with_a_summary_in_the_ui_language(declared: Chat) -> None:
    declared.api.chat.turns = [
        [call('list_documents'), ('tool_output', {'call_id': 'c1'}), ('model_output', {'content': 'done'})]
    ]
    await declared.turn('q', 'a1', user_language='nl-NL')

    closing = [event['data'] for event in declared.socket if event['type'] == 'status'][-1]
    assert closing == {'action': 'summary', 'description': '1 tool aangeroepen in minder dan een seconde', 'done': True}


@pytest.mark.parametrize(
    'output,expected',
    [
        ({'error': 'not_readable'}, 'Could not open document'),
        ({'error': 'processing_failed'}, 'Could not open document'),
        ({'error': 'connection_required', 'elements': [{'type': 'action-required'}]}, 'Could not open document'),
        ({'elements': [{'type': 'document', 'id': 'doc'}]}, 'Opened document'),
        ({'attachments': [{'status': 'processing'}]}, 'Opened document'),
        ({'attachments': [{'status': 'ready'}], 'text': 'Another hit failed'}, 'Opened document'),
        ({'text': 'Already attached; still processing.'}, 'Opened document'),
        ({'error': 'failed', 'elements': [{'type': 'document'}]}, 'Could not open document'),
    ],
)
def test_attach_summary_reflects_the_agent_outcome(output: dict, expected: str) -> None:
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.tool_statuses = {
        'attach_live_document': {
            'done': {'template': 'Opened document'},
            'failed': {'template': 'Could not open document'},
        }
    }
    turn.running['attach'] = ('attach_live_document', {})
    turn.end_tool({'call_id': 'attach', **output})
    assert turn.settling == [
        {'action': 'attach_live_document', 'description': expected, 'call_id': 'attach', 'done': True}
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('resume', [False, True])
async def test_attached_batch_merges_files_once_and_skips_individual_mismatches(monkeypatch, resume):
    documents = [
        {
            'type': 'attached-document',
            'id': 'owui-attachments-alice/' + source,
            'title': source,
            'filename': source + '.pdf',
            'collection_key': 'owui-attachments-alice',
            'file_id': source,
            'job_id': 'job-' + source,
            'document_ref': {'grant_id': 'g', 'drive_id': 'd', 'item_id': source, 'etag': 'v1'},
            'provider': 'onedrive',
            'web_url': 'https://files.test/' + source,
            'content_type': 'application/pdf',
            'ready': source != 'pending',
            'readable': True,
        }
        for source in ['ready', 'mismatch', 'pending']
    ]

    async def register(user_id, record):
        if record['source_id'] == 'mismatch':
            raise agent_v2.live_documents.AttachmentMismatch(403, 'Wrong owner')
        return SimpleNamespace(
            id=record['source_id'],
            filename=record['name'],
            meta={
                'collection_name': record['collection_key'],
                'status': 'processing' if record['source_id'] == 'pending' else 'completed',
                'source': {'provider': record['provider'], 'ref': record['provider_ref']},
                'web_url': record['web_url'],
                'attached_by': record['attached_by'],
            },
        )

    registration = AsyncMock(side_effect=register)
    monkeypatch.setattr(agent_v2.live_documents, 'register_attachment', registration)
    stored = {'files': [{'id': 'existing', 'name': 'Existing upload'}]}
    get_message = AsyncMock(return_value=stored)
    upsert = AsyncMock()
    monkeypatch.setattr(Chats, 'get_message_by_id_and_message_id', get_message)
    monkeypatch.setattr(Chats, 'upsert_message_to_chat_by_id_and_message_id', upsert)
    payload = {'call_id': 'attach', 'elements': documents, 'text': 'Attached two files.'}
    event = ChatEvent('tool_output', {'stream': 'root', 'payload': payload})

    async def stream(*args, **kwargs):
        yield event

    turn = agent_v2.AgentTurn(
        SimpleNamespace(chat_stream=stream),
        {'user_id': 'alice', 'chat_id': 'chat', 'message_id': 'message'},
        'owui:user:alice',
    )
    turn.emitter = AsyncMock()
    turn.thread_id = 'thread'
    turn.running['attach'] = ('attach_live_document', {})
    for replay in range(2):
        if resume:
            await turn.resume()
        else:
            await turn.render_event(event)
        update = upsert.await_args.args[2]
        assert [file['id'] for file in update['files']] == ['existing', 'ready', 'pending']
        assert [file.get('status') for file in update['files'][1:]] == ['uploaded', 'processing']
        assert upsert.await_count == get_message.await_count == turn.emitter.await_count == replay + 1
        turn.emitter.assert_awaited_with({'type': 'chat:message:files', 'data': update})
        stored.update(update)
    registered = [
        (call.args[0], call.args[1]['source_id'], call.args[1]['attached_by']) for call in registration.await_args_list
    ]
    assert registered == [('alice', source, 'agent') for source in ['ready', 'mismatch', 'pending']] * 2
    if not resume:
        assert len(turn.settling) == 1
        assert turn.settling[0]['description'] != 'Could not open document'


@pytest.mark.parametrize(
    'hits,titles',
    [
        ('first', 'Budget'),
        (['first', 'unknown', 'second'], 'Budget, Minutes'),
        (['second', 'first'], 'Minutes, Budget'),
        (['unknown', None, {}, 'empty', 'missing'], None),
        ([], None),
        (None, None),
    ],
)
def test_attach_status_binds_titles_from_hit_lists(hits, titles) -> None:
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.elements = {
        'first': {'title': 'Budget'},
        'second': {'title': 'Minutes'},
        'empty': {'title': ' '},
        'missing': {},
    }
    turn.tool_statuses = {
        'attach_live_document': {
            'running': {
                'template': 'Opening {{titles}}...',
                'fallback': 'Opening documents...',
                'params': {'titles': 'element.hits.title'},
            },
            'done': {
                'template': 'Opened {{titles}}',
                'fallback': 'Opened documents',
                'params': {'titles': 'element.hits.title'},
            },
        }
    }
    arguments = {'hits': hits}
    params = {'titles': titles} if titles else {}
    assert turn.tool_status('attach_live_document', arguments) == {
        'action': 'attach_live_document',
        'description': 'Opening {{titles}}...' if titles else 'Opening documents...',
        **params,
    }
    turn.running['attach'] = ('attach_live_document', arguments)
    turn.end_tool({'call_id': 'attach', 'elements': [{'type': 'document', 'id': 'opened'}]})
    assert turn.settling == [
        {
            'action': 'attach_live_document',
            'description': 'Opened {{titles}}' if titles else 'Opened documents',
            **params,
            'call_id': 'attach',
            'done': True,
        }
    ]


@pytest.mark.parametrize('state', ['off', 'auto', 'required', 'unexpected', True, None])
@pytest.mark.parametrize('allowed', [False, True])
def test_mail_states_are_gated_on_the_server(state, allowed):
    tools = agent_v2._tools({'features': {'live_mail': state}}, False, False, allowed, False, False)['tools']
    expected = state if allowed and state in ('auto', 'required') else 'off'
    assert tools['search_mail'] == tools['read_mail'] == expected
    assert tools['search_live_documents'] == 'off'


@pytest.mark.asyncio
async def test_mail_sources_link_to_outlook_without_creating_files(chat: Chat):
    card = {
        'id': 'mail-ref',
        'type': 'mail-reference',
        'title': 'Budget approved',
        'source_url': 'https://outlook.office.com/mail/id/example',
    }
    text = {'id': 'mail-text', 'type': 'mail-text', 'ref': 'mail-ref', 'text': 'Approved: 42000.'}
    chat.api.chat.turns = [[found(card, text), answered('Approved', cited(8, 'mail-text', 'mail-ref'))]]
    assert content(await chat.turn('What was approved?', 'a1')) == 'Approved [1]'
    source = next(event['data'] for event in chat.socket if event['type'] == 'source')
    assert source['source']['url'] == card['source_url']
    assert source['source']['provider'] == 'outlook_mail'
    assert 'file_id' not in source['metadata'][0]
    assert not any(event['type'] in ('files', 'chat:message:files') for event in chat.socket)
    assert not chat.messages['chat', 'a1'].get('files')


@pytest.mark.asyncio
async def test_a_cited_search_result_is_a_snippet_source(chat: Chat):
    url = 'https://example.com/products/widgets/alpha'
    result = {
        'id': url,
        'ref': url,
        'type': 'search-result',
        'url': url,
        'title': 'Alpha widgets | Build better widgets',
        'text': 'Widget-A12 has 12 clamps ... Widget-B48 introduces a 48-clamp design',
    }
    chat.api.chat.turns = [[found(result), answered('48 clamps', cited(9, url, url))]]
    assert content(await chat.turn('How many clamps?', 'a1')) == '48 clamps [1]'
    source = next(event['data'] for event in chat.socket if event['type'] == 'source')
    assert source['source'] == {'id': url, 'name': result['title'], 'url': url}
    assert source['document'] == [result['text']]
    assert source['metadata'][0]['granularity'] == 'snippet'
    assert source['metadata'][0]['name'] == result['title']


@pytest.mark.asyncio
async def test_a_cited_live_document_hit_is_a_file_snippet_source(chat: Chat):
    url = 'https://tenant-my.sharepoint.com/personal/alex/Documents/Plans/Q3%20plan.pptx'
    hit = {
        'id': 'hit-1',
        'ref': 'hit-1',
        'type': 'live-document',
        'title': 'Q3 plan.pptx',
        'filename': 'Q3 plan.pptx',
        'web_url': url,
        'provider': 'onedrive',
        'text': 'Q3 plan Widget launch in September',
    }
    chat.api.chat.turns = [[found(hit), answered('September', cited(9, 'hit-1', 'hit-1'))]]
    assert content(await chat.turn('When is the launch?', 'a1')) == 'September [1]'
    source = next(event['data'] for event in chat.socket if event['type'] == 'source')
    assert source['source'] == {'id': 'hit-1', 'name': 'Q3 plan.pptx', 'url': url, 'provider': 'onedrive'}
    assert source['document'] == [hit['text']]
    assert source['metadata'][0]['granularity'] == 'file-snippet'
    assert not any(event['type'] in ('files', 'chat:message:files') for event in chat.socket)


@pytest.mark.asyncio
@pytest.mark.parametrize('success', [True, False])
async def test_read_mail_status_reports_refusals(success):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.tool_statuses = {
        'read_mail': {'done': {'template': 'Read email'}, 'failed': {'template': 'Could not read email'}}
    }
    turn.running['read'] = ('read_mail', {})
    output = (
        {'elements': [{'type': 'mail-text'}]}
        if success
        else {'error': 'not_found', 'text': 'Mail request refused: not_found'}
    )
    turn.end_tool({'call_id': 'read', **output})
    assert turn.settling[0]['description'] == ('Read email' if success else 'Could not read email')


def test_status_params_join_list_arguments():
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    declared = {'params': {'keywords': 'argument.keywords'}}
    assert turn.tool_params(declared, {'keywords': ['begroting', ' ', 'fietspad']}, None) == {
        'keywords': 'begroting, fietspad'
    }


@pytest.mark.asyncio
async def test_a_call_shows_running_only_after_the_reasoning_that_led_to_it() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    chunks = await turn.render(
        ChatEvent(
            'model_output',
            {
                'stream': 'root',
                'payload': {
                    'content': '',
                    'reasoning': 'Search the files.',
                    'tool_calls': [{'id': 'c1', 'name': 'search_live_documents'}],
                },
            },
        )
    )
    assert any('reasoning_content' in str(chunk) for chunk in chunks)
    assert not turn.emitter.call_args_list
    await turn.start_pending_tools()
    assert turn.emitter.call_args_list[0].args[0]['data']['done'] is False


@pytest.mark.parametrize('matches', [None, 143])
def test_search_mail_status_keeps_order_and_filters(matches):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.tool_statuses = {
        'search_mail': {
            'done': {
                'template': 'Searched your mail for "{{keywords}}": {{matches}} emails',
                'fallback': 'Searched your mail for "{{keywords}}": no emails',
                'params': {'keywords': 'argument.keywords', 'matches': 'output.first.mail-reference.matches'},
            }
        }
    }
    status = turn.tool_status(
        'search_mail',
        {
            'keywords': ['Acme'],
            'order': 'newest',
            'from_addresses': ['@acme.example'],
            'to_addresses': ['a@example.test'],
            'cc_addresses': ['b@example.test'],
        },
        {'elements': [{'type': 'mail-reference', 'matches': matches}] if matches else []},
    )
    assert '({{options}})' in status['description']
    assert status['options'] == 'newest first; From: @acme.example; To: a@example.test; Cc: b@example.test'
    assert len(status['mail_options']) == 4
    assert ('no emails' in status['description']) == (matches is None)


def test_plain_mail_status_is_unchanged():
    from open_webui.utils.mail_status import mail_search_status

    status = {'description': 'Searched your mail for "{{keywords}}": no emails', 'keywords': 'Acme'}
    assert mail_search_status(status, {'keywords': ['Acme']}) == status


IMAGE_BYTES = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD1sAAAAASUVORK5CYII='
)
IMAGE_URL = 'data:image/png;base64,' + base64.b64encode(IMAGE_BYTES).decode()
IMAGE_REFERENCE = {
    'id': 'a' * 32,
    'sha256': hashlib.sha256(IMAGE_BYTES).hexdigest(),
    'size': len(IMAGE_BYTES),
    'media_type': 'image/png',
    'name': 'photo.png',
}


@pytest.fixture
def image_actor():
    requester = acting._requester_ref.set('owui:user:alice')
    resolver = acting._token_resolver.set(AsyncMock(return_value='fictional-login:owui:user:alice'))
    try:
        yield
    finally:
        acting._token_resolver.reset(resolver)
        acting._requester_ref.reset(requester)


@pytest.fixture
def image_upload(monkeypatch, image_actor, chat):
    async def stored(path, body, *, as_user, params):
        thread_id = params['thread_id']
        owner = ('soev_test_cred-runtime_test-secret', as_user)
        assert chat.api.chat.threads[thread_id]['owner'] == owner
        chat.api.images[IMAGE_REFERENCE['id']] = {'thread_id': thread_id, 'owner': owner, 'reference': IMAGE_REFERENCE}
        return IMAGE_REFERENCE

    upload = AsyncMock(side_effect=stored)
    monkeypatch.setattr(SoevClient, 'post_bytes', upload)
    return upload


@pytest.fixture
def saved_image(tmp_path, monkeypatch):
    path = tmp_path / 'photo.png'
    path.write_bytes(IMAGE_BYTES)
    file = SimpleNamespace(id='saved-image', user_id='alice', filename='photo.png', path=str(path), meta={})
    file.lookup = AsyncMock(return_value=file)
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', file.lookup)
    monkeypatch.setattr(
        agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=SimpleNamespace(id='alice', role='user'))
    )
    monkeypatch.setattr(agent_v2.Storage, 'get_file', lambda path: path)

    async def update(file_id, meta):
        assert file_id == file.id
        file.meta.update(meta)
        return file

    file.update = AsyncMock(side_effect=update)
    monkeypatch.setattr(agent_v2.Files, 'update_file_metadata_by_id', file.update)
    return file


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'entry', [{'type': 'image', 'id': 'saved-image'}, {'content_type': 'image/jpg', 'url': 'saved-image'}]
)
async def test_saved_image_upload_is_reused_after_access_check_on_retry(chat, image_upload, saved_image, entry):
    metadata = {'user_message': {'content': 'describe', 'files': [entry]}}
    for index in range(2):
        await chat.turn('describe', f'a{index}', 'a0' if index else None, **metadata)
        assert chat.mutations()[-1][1]['input']['images'] == [IMAGE_REFERENCE]
    image_upload.assert_awaited_once_with(
        '/v1/chat/images', IMAGE_BYTES, as_user='owui:user:alice', params={'name': 'photo.png', 'thread_id': 'thr-1'}
    )
    assert saved_image.meta['soev_image'] == IMAGE_REFERENCE
    assert saved_image.meta['soev_image_thread'] == 'thr-1'
    assert saved_image.lookup.await_count == 2
    assert saved_image.update.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['bytes', 'caller', 'thread', 'unscoped'])
async def test_image_cache_does_not_reuse_changed_bytes_or_another_callers_reference(
    chat, image_upload, saved_image, change
):
    metadata = {'user_message': {'content': 'describe', 'files': [{'type': 'image', 'id': saved_image.id}]}}
    await chat.turn('describe', 'a1', **metadata)
    if change == 'bytes':
        Path(saved_image.path).write_bytes(IMAGE_BYTES + b'changed')
    elif change == 'caller':
        saved_image.meta['soev_image_user'] = 'owui:user:bob'
    elif change == 'thread':
        saved_image.meta['soev_image_thread'] = 'another-thread'
    else:
        saved_image.meta.pop('soev_image_thread')
    await chat.turn('describe', 'a2', 'a1', **metadata)
    assert image_upload.await_count == 2


@pytest.mark.asyncio
async def test_image_upload_uses_existing_thread_without_reservation(chat, image_actor):
    await chat.turn('earlier', 'a1')
    chunks = await chat.turn(
        'describe', 'a2', 'a1', user_message={'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL}]}
    )
    assert not any('error' in chunk for chunk in chunks)
    upload = next(r for r in chat.api.requests if r.url.path == '/v1/chat/images')
    assert dict(upload.url.params) == {'name': 'image', 'thread_id': 'thr-1'}
    assert [path for path, _ in chat.mutations()] == ['/v1/chat/threads', '/v1/chat/threads/thr-1/inputs']
    reference = chat.mutations()[-1][1]['input']['images'][0]
    assert chat.api.images[reference['id']]['thread_id'] == 'thr-1'


@pytest.mark.asyncio
@pytest.mark.parametrize('selected_version', [False, True])
async def test_platform_image_upload_uses_mapped_thread_or_selected_version(
    chat, image_actor, saved_image, monkeypatch, selected_version
):
    message = {'content': 'describe', 'files': [{'type': 'image', 'id': saved_image.id}]}
    await chat.turn('describe', 'a1', user_message=message)
    original = copy.deepcopy(saved_image.meta['soev_image'])
    child = await identity.build_client().chat_post('/v1/chat/threads/thr-1/fork', {'at': 1}, as_user='owui:user:alice')
    monkeypatch.setattr(threads, 'enabled', lambda: True)
    organizations = SimpleNamespace(
        list=AsyncMock(return_value=[threads.Organization(id='conversation', thread_id='thr-1')])
    )
    target = child['thread_id'] if selected_version else 'thr-1'
    response = await agent_v2.call_agent_v2(
        {'stream': False},
        {
            'user_id': 'alice',
            'chat_id': target if selected_version else 'conversation',
            'message_id': 'next-answer',
            'user_message': message,
        },
        agent='test',
        model='llm',
        organizations=organizations,
    )
    assert isinstance(response, dict), response
    assert saved_image.meta['soev_image_thread'] == target
    uploads = [r for r in chat.api.requests if r.url.path == '/v1/chat/images']
    assert len(uploads) == 1 + int(selected_version)
    assert uploads[-1].url.params['thread_id'] == target
    assert (saved_image.meta['soev_image'] == original) is (not selected_version)
    assert chat.mutations()[-1][0] == f'/v1/chat/threads/{target}/inputs'


@pytest.mark.asyncio
@pytest.mark.parametrize('platform_threads', [False, True])
async def test_first_image_reserves_then_uploads_then_opens_with_agent_and_thread(
    chat, image_actor, monkeypatch, platform_threads
):
    monkeypatch.setattr(threads, 'enabled', lambda: platform_threads)
    organizations = SimpleNamespace(list=AsyncMock(return_value=[]), put=AsyncMock())
    metadata = {
        'user_id': 'alice',
        'chat_id': 'new-chat',
        'message_id': 'answer',
        'new_thread': True,
        'folder_id': 'folder',
        'user_message': {'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL}]},
    }
    response = await agent_v2.call_agent_v2(
        {'stream': False}, metadata, agent='test', model='llm', organizations=organizations
    )
    assert isinstance(response, dict), response
    assert response['choices'][0]['message']['content'] == 'Answer: describe'
    requests = [r for r in chat.api.requests if r.method == 'POST' and r.url.path.startswith('/v1/chat/')]
    assert [r.url.path for r in requests] == ['/v1/chat/threads:reserve', '/v1/chat/images', '/v1/chat/threads']
    assert json.loads(requests[0].content) == {'agent': 'test', 'title': None, 'temporary': False}
    assert requests[1].url.params['thread_id'] == 'thr-1'
    opening = json.loads(requests[2].content)
    assert opening['agent'] == 'test' and opening['thread_id'] == 'thr-1'
    assert chat.api.images[opening['input']['images'][0]['id']]['thread_id'] == 'thr-1'
    if platform_threads:
        organizations.put.assert_awaited_once_with(
            'alice', threads.Organization(id='new-chat', thread_id='thr-1', folder_id='folder')
        )


@pytest.mark.asyncio
async def test_image_cache_is_uploaded_again_in_another_chat_after_origin_is_deleted(chat, image_actor, saved_image):
    metadata = {'user_message': {'content': 'describe', 'files': [{'type': 'image', 'id': saved_image.id}]}}
    await chat.turn('describe', 'a1', **metadata)
    first = copy.deepcopy(saved_image.meta)
    await identity.build_client().chat_delete('/v1/chat/threads/thr-1', as_user='owui:user:alice')
    chunks = await chat.turn('describe', 'a2', chat_id='another-chat', **metadata)
    assert not any('error' in chunk for chunk in chunks)
    assert first['soev_image_thread'] == 'thr-1'
    assert saved_image.meta['soev_image_thread'] == 'thr-2'
    assert saved_image.meta['soev_image']['id'] != first['soev_image']['id']
    assert [r.url.params['thread_id'] for r in chat.api.requests if r.url.path == '/v1/chat/images'] == [
        'thr-1',
        'thr-2',
    ]
    assert chat.mutations()[-1][1]['input']['images'] == [saved_image.meta['soev_image']]


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['regenerate', 'edit', 'copy'])
async def test_image_uses_owned_source_when_branch_is_created_during_turn(chat, image_actor, saved_image, operation):
    await chat.turn('first', 'a1')
    await chat.turn('second', 'a2', 'a1')
    chat_id = 'copy' if operation == 'copy' else 'chat'
    if operation == 'copy':
        chat.messages['copy', 'a1'] = copy.deepcopy(chat.messages['chat', 'a1'])
    chunks = await chat.turn(
        'changed',
        'new-answer',
        'a1',
        chat_id=chat_id,
        user_message={'content': 'changed', 'files': [{'type': 'image', 'id': saved_image.id}]},
    )
    assert not any('error' in chunk for chunk in chunks)
    assert saved_image.meta['soev_image_thread'] == 'thr-1'
    assert chat.mutations()[-2][0] == '/v1/chat/threads/thr-1/fork'
    assert chat.mutations()[-1][0] == '/v1/chat/threads/thr-2/inputs'
    assert len([r for r in chat.api.chat.requests if r.url.path.endswith('/fork')]) == 1


@pytest.mark.asyncio
async def test_refused_first_turn_retains_reservation_upload_and_organization(chat, image_actor, monkeypatch):
    monkeypatch.setattr(threads, 'enabled', lambda: True)
    organizations = SimpleNamespace(list=AsyncMock(return_value=[]), put=AsyncMock())
    monkeypatch.setattr(chat.api.chat, '_refusal', lambda *args, **kwargs: chat.api.chat.problem(422, 'invalid_field'))
    response = await agent_v2.call_agent_v2(
        {'stream': False},
        {
            'user_id': 'alice',
            'chat_id': 'new-chat',
            'new_thread': True,
            'user_message': {'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL}]},
        },
        agent='test',
        model='llm',
        organizations=organizations,
    )
    assert isinstance(response, JSONResponse) and response.status_code == 422
    assert chat.api.chat.threads['thr-1']['state'] == 'reserved'
    assert chat.api.chat.threads['thr-1']['events'] == []
    assert len(chat.api.images) == 1
    organizations.put.assert_awaited_once_with('alice', threads.Organization(id='new-chat', thread_id='thr-1'))


@pytest.mark.asyncio
async def test_saved_image_access_is_checked_before_using_cached_reference(
    chat, image_upload, saved_image, monkeypatch
):
    saved_image.user_id = 'bob'
    saved_image.meta = {'soev_image': IMAGE_REFERENCE, 'soev_image_user': 'owui:user:alice'}
    access = AsyncMock(return_value=False)
    monkeypatch.setattr(agent_v2, 'has_access_to_file', access)
    chunks = await chat.turn(
        'describe', 'a1', user_message={'content': 'describe', 'files': [{'type': 'image', 'id': saved_image.id}]}
    )
    assert chunks[0]['error']['code'] == 'images_unavailable'
    assert chat.mutations() == []
    image_upload.assert_not_awaited()
    access.assert_awaited_once()


@pytest.mark.asyncio
async def test_temporary_chat_images_come_only_from_current_user_message(chat, image_upload, monkeypatch):
    update = AsyncMock()
    monkeypatch.setattr(agent_v2.Files, 'update_file_metadata_by_id', update)
    await chat.turn(
        'describe',
        'a1',
        chat_id='local:test',
        user_message={
            'content': [{'type': 'text', 'text': 'describe'}, {'type': 'image_url', 'image_url': {'url': 'ignored'}}],
            'files': [{'type': 'image', 'url': IMAGE_URL, 'name': 'photo.png'}, {'type': 'file', 'id': 'document'}],
        },
        files=[{'type': 'image', 'url': 'ignored'}] * 5,
        form_data={'messages': [{'role': 'user', 'files': [{'type': 'image', 'url': 'old image'}]}]},
    )
    sent = chat.mutations()[-1][1]['input']
    assert sent == {
        'text': 'describe',
        'knowledge': [],
        'documents': 'off',
        'tools': WEB_SEARCH_OFF,
        'images': [IMAGE_REFERENCE],
    }
    image_upload.assert_awaited_once_with(
        '/v1/chat/images', IMAGE_BYTES, as_user='owui:user:alice', params={'name': 'photo.png', 'thread_id': 'thr-1'}
    )
    update.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_more_than_four_images_refuses_before_upload_or_turn(chat, image_upload, language):
    chunks = await chat.turn(
        'describe',
        'a1',
        user_language=language,
        user_message={'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL}] * 5},
    )
    assert chunks[0]['error']['code'] == 'images_unavailable'
    assert ('maximaal 4' if language == 'nl-NL' else 'at most 4') in chunks[0]['error']['message']
    assert chat.mutations() == []
    image_upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_four_images_are_allowed(chat, image_upload):
    await chat.turn(
        'describe', 'a1', user_message={'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL}] * 4}
    )
    assert chat.mutations()[-1][1]['input']['images'] == [IMAGE_REFERENCE] * 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'url',
    [
        'data:text/plain;base64,aGk=',
        'data:image/png;base64,!!!',
        'data:image/png;base64,',
        'data:image/png;base64,a',
        'data:image/png,raw',
    ],
)
async def test_invalid_image_data_url_refuses_turn(chat, image_upload, url):
    chunks = await chat.turn(
        'describe',
        'a1',
        user_message={'content': 'describe', 'files': [{'type': 'image', 'url': url, 'name': 'bad.png'}]},
    )
    assert chunks[0]['error']['code'] == 'images_unavailable'
    assert 'bad.png (invalid image data)' in chunks[0]['error']['message']
    assert chat.mutations() == []
    image_upload.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('status,reason', [(413, '10 MiB'), (415, 'PNG, JPEG, WebP')])
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_image_upload_validation_errors_name_the_file(chat, image_upload, status, reason, language):
    image_upload.side_effect = SoevApiError(status, 'image_invalid', 'upstream detail')
    chunks = await chat.turn(
        'describe',
        'a1',
        user_language=language,
        user_message={'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL, 'name': 'bad.png'}]},
    )
    error = chunks[0]['error']
    assert error['code'] == 'images_unavailable'
    assert 'bad.png' in error['message'] and reason in error['message']
    assert ('Verwijder' if language == 'nl-NL' else 'Remove') in error['message']
    assert chat.mutations() == [('/v1/chat/threads:reserve', {'agent': 'test', 'title': None, 'temporary': False})]


@pytest.mark.asyncio
async def test_other_image_upload_errors_refuse_the_turn_as_unavailable(chat, image_upload):
    image_upload.side_effect = SoevApiError(503, 'service_unavailable', 'soev-api returned HTTP 503')
    chunks = await chat.turn(
        'describe', 'a1', user_message={'content': 'describe', 'files': [{'type': 'image', 'url': IMAGE_URL}]}
    )
    assert chunks == [agent_v2._error('service_unavailable', diagnostics={'status': 503, 'upstream_status': 503})]
    assert chat.status == 503
    assert chat.mutations() == [('/v1/chat/threads:reserve', {'agent': 'test', 'title': None, 'temporary': False})]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('features', 'state'),
    [
        ({'document_writer': True, 'document_writer_required': True}, 'required'),
        ({'document_writer': True}, 'auto'),
        ({'document_writer': False}, 'off'),
        ({'document_writer': False, 'document_writer_required': True}, 'off'),
        ({}, 'off'),
    ],
)
@pytest.mark.parametrize('allowed', [True, False])
async def test_documents_sends_its_state_on_every_turn(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, features: dict, state: str, allowed: bool
) -> None:
    monkeypatch.setattr(agent_v2, '_documents_allowed', AsyncMock(return_value=allowed))
    for index in range(2):
        await chat.turn('question', f'a{index}', 'a0' if index else None, features=features)
        sent = chat.mutations()[-1][1]['input']
        assert sent['documents'] == (state if allowed else 'off')
        assert sent['tools'] == WEB_SEARCH_OFF


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('tenant', 'enabled', 'role', 'permitted', 'allowed'),
    [
        (False, True, 'admin', True, False),
        (True, False, 'admin', True, False),
        (True, True, 'admin', False, False),
        (True, True, 'user', True, True),
        (True, True, 'user', False, False),
        (True, True, None, True, False),
    ],
    ids=['tenant-off', 'enable-off', 'admin', 'user-permitted', 'user-denied', 'unknown-user'],
)
async def test_documents_allowed_needs_tenant_setting_and_permission(
    monkeypatch: pytest.MonkeyPatch, tenant: bool, enabled: bool, role: str | None, permitted: bool, allowed: bool
) -> None:
    async def config_get(key: str, default=None):
        return {'document_writer.enable': enabled, 'user.permissions': {}}.get(key, default)

    user = SimpleNamespace(id='u1', role=role) if role else None
    monkeypatch.setattr(
        agent_v2, 'feature_enabled', AsyncMock(side_effect=lambda key: tenant if key == 'document_writer' else False)
    )
    monkeypatch.setattr(agent_v2.Config, 'get', config_get)
    monkeypatch.setattr(agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=user))
    permission = AsyncMock(return_value=permitted)
    monkeypatch.setattr(agent_v2, 'has_permission', permission)
    assert await agent_v2._documents_allowed('u1') is allowed
    if tenant and enabled and role == 'user':
        permission.assert_awaited_once_with('u1', 'features.document_writer', {})


@pytest.mark.asyncio
@pytest.mark.parametrize('format', ['markdown', 'html'])
async def test_documents_stream_as_answer_text_with_ordinary_citations(chat: Chat, format: str) -> None:
    opening = f'<document title="Report" format="{format}">'
    before = opening + ('<p>Claim' if format == 'html' else '# Claim')
    after = ('</p>' if format == 'html' else '') + '</document>'
    chat.api.chat.turns = [
        [
            found(DOCUMENT, CHUNK),
            ('delta', {'text': before}),
            ('citation', cited(len(before), 'source-a')),
            ('delta', {'text': after}),
            answered(before + after, cited(len(before), 'source-a')),
        ]
    ]
    chunks = await chat.turn('write a report', 'a1', features={'document_writer': True})
    assert content(chunks).endswith(before + ' [1]' + after)
    assert panel(chunks, chat.socket) == [1]


def stored_chat(count: int, *, size: int = 10) -> SimpleNamespace:
    """A pre-cutover chat of `count` messages m1..mN, alternating user and assistant."""
    messages = {
        f'm{index}': {
            'id': f'm{index}',
            'parentId': f'm{index - 1}' if index > 1 else None,
            'role': 'user' if index % 2 else 'assistant',
            'content': f'message {index} ' + 'x' * size,
        }
        for index in range(1, count + 1)
    }
    return SimpleNamespace(chat={'history': {'messages': messages, 'currentId': f'm{count}'}})


def sent_text(chat: Chat) -> str:
    return chat.mutations()[-1][1]['input']['text']


@pytest.mark.asyncio
async def test_a_pre_cutover_chat_starts_its_thread_with_the_conversation(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Chats, 'get_chat_by_id', AsyncMock(return_value=stored_chat(4)))
    await chat.turn('and now?', 'a5', 'm4')
    assert sent_text(chat) == (
        'Earlier in this conversation:\n\nuser: message 1 xxxxxxxxxx\n\nassistant: message 2 xxxxxxxxxx'
        '\n\nuser: message 3 xxxxxxxxxx\n\nassistant: message 4 xxxxxxxxxx\n\n---\n\nand now?'
    )


@pytest.mark.asyncio
async def test_a_long_pre_cutover_chat_sends_its_first_and_last_three_exchanges(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Chats, 'get_chat_by_id', AsyncMock(return_value=stored_chat(20)))
    await chat.turn('and now?', 'a21', 'm20')
    text = sent_text(chat)
    kept = [int(line.split()[2]) for line in text.split('\n\n') if line.startswith(('user:', 'assistant:'))]
    assert kept == [1, 2, 3, 4, 5, 6, 15, 16, 17, 18, 19, 20]
    assert '(... 8 messages left out ...)' in text


@pytest.mark.asyncio
async def test_the_conversation_is_cut_evenly_to_the_text_limit(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Chats, 'get_chat_by_id', AsyncMock(return_value=stored_chat(12, size=20_000)))
    await chat.turn('and now?', 'a13', 'm12')
    text = sent_text(chat)
    assert len(text) <= agent_v2.TEXT_CHARACTERS
    assert text.endswith('\n\n---\n\nand now?')
    assert text.count('...') == 12


@pytest.mark.asyncio
async def test_a_turn_on_a_thread_sends_no_earlier_conversation(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    stored = AsyncMock(return_value=stored_chat(4))
    monkeypatch.setattr(Chats, 'get_chat_by_id', stored)
    await chat.turn('first', 'a1')
    await chat.turn('second', 'a2', 'a1')
    assert sent_text(chat) == 'second'
    stored.assert_not_awaited()


@pytest.mark.asyncio
async def test_answered_model_is_stored_and_announced_when_reported(chat: Chat) -> None:
    chat.api.chat.turns = [[('model_output', {'content': 'Hi', 'answered_model': 'fallback-llm'})]]
    await chat.turn('first', 'a1')
    assert chat.messages['chat', 'a1']['meta']['answered_model'] == 'fallback-llm'
    assert {'type': 'chat:completion', 'data': {'answered_model': 'fallback-llm'}} in chat.socket


@pytest.mark.asyncio
async def test_no_answered_model_without_a_report(chat: Chat) -> None:
    await chat.turn('first', 'a1')
    assert 'answered_model' not in chat.messages['chat', 'a1']['meta']
    assert not [event for event in chat.socket if event['type'] == 'chat:completion']


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['mail-text', 'mail-reference'])
async def test_mail_provider_comes_from_element_type(kind, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', lookup)
    element = {'id': 'mail', 'ref': 'mail', 'type': kind, 'text': 'Mail body'}
    whole = {'title': 'Unrelated title', 'source_url': 'https://example.test/message'}
    source = agent_v2.Citations().add(await agent_v2._as_source(element, whole))
    assert source['source']['provider'] == 'outlook_mail'
    lookup.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('provider', [None, 'onedrive', 'another_provider'])
async def test_document_provider_comes_only_from_file_metadata(provider, monkeypatch):
    file = SimpleNamespace(meta={'source': {'provider': provider}}) if provider else None
    lookup = AsyncMock(return_value=file)
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', lookup)
    whole = {
        'source_id': 'file-id',
        'title': 'Outlook OneDrive',
        'source_url': 'https://outlook.office.com/mail/id/looks-like-mail',
    }
    source = agent_v2.Citations().add(await agent_v2._as_source(CHUNK, whole))
    assert source['source'].get('provider') == provider
    lookup.assert_awaited_once_with('file-id')


@pytest.mark.asyncio
async def test_web_sources_do_not_infer_provider_from_urls_or_names(monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(agent_v2.Files, 'get_file_by_id', lookup)
    whole = {'title': 'OneDrive', 'source_url': 'https://tenant.sharepoint.com/document'}
    source = agent_v2.Citations().add(await agent_v2._as_source(CHUNK, whole))
    assert 'provider' not in source['source']
    lookup.assert_not_awaited()


@pytest.mark.parametrize('declared', [True, False])
def test_list_failure_uses_declared_status_or_the_generic_label(declared):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.tool_statuses = {
        'list_live_folder': {
            'running': {'template': 'Browsing your files...'},
            'done': {'template': 'Browsed your files'},
            **({'failed': {'template': 'Could not browse your files'}} if declared else {}),
        }
    }
    turn.running['browse'] = ('list_live_folder', {})
    turn.end_tool({'call_id': 'browse', 'error': 'invalid arguments'})
    assert turn.settling == [
        {
            'action': 'list_live_folder',
            'call_id': 'browse',
            'done': True,
            'description': 'Could not browse your files',
        }
    ]


@pytest.mark.parametrize(
    'arguments,expected', [({'folder': 'Plans'}, 'Could not browse {{folder}}'), ({}, 'Could not browse your files')]
)
def test_failed_status_parameters_use_the_declared_fallback(arguments, expected):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.tool_statuses = {
        'list_live_folder': {
            'failed': {
                'template': 'Could not browse {{folder}}',
                'fallback': 'Could not browse your files',
                'params': {'folder': 'argument.folder'},
            }
        }
    }
    turn.running['browse'] = ('list_live_folder', arguments)
    turn.end_tool({'call_id': 'browse', 'error': 'not_found'})
    assert turn.settling[0]['description'] == expected
    if arguments:
        assert turn.settling[0]['folder'] == 'Plans'


@pytest.mark.parametrize(
    'arguments,matches,expected',
    [
        ({'keywords': ['vink']}, 3, 'Searched your mail for "{{keywords}}": {{matches}} emails'),
        (
            {'keywords': [], 'from_addresses': ['ann@example.test']},
            3,
            'Searched your mail for sender {{from}}: {{matches}} emails',
        ),
        ({'keywords': ['vink']}, None, 'Searched your mail for "{{keywords}}": no emails'),
        (
            {'keywords': [], 'from_addresses': ['ann@example.test']},
            None,
            'Searched your mail for sender {{from}}: no emails',
        ),
    ],
)
def test_done_status_takes_the_first_fallback_it_can_fill(arguments, matches, expected):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.tool_statuses = {
        'search_mail': {
            'done': {
                'template': 'Searched your mail for "{{keywords}}": {{matches}} emails',
                'fallback': [
                    'Searched your mail for sender {{from}}: {{matches}} emails',
                    'Searched your mail for "{{keywords}}": no emails',
                    'Searched your mail for sender {{from}}: no emails',
                ],
                'params': {
                    'keywords': 'argument.keywords',
                    'from': 'argument.from_addresses',
                    'matches': 'output.first.mail-reference.matches',
                },
            }
        }
    }
    turn.running['find'] = ('search_mail', arguments)
    cards = [{'type': 'mail-reference', 'id': 'm1', 'matches': matches}] if matches else []
    turn.end_tool({'call_id': 'find', 'elements': cards})
    assert turn.settling[0]['description'] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['document-text', 'chunk'])
async def test_citation_metadata_distinguishes_document_reads_from_chunks(kind):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    turn.attached = AsyncMock()
    element = {'type': kind, 'id': 'text', 'ref': 'doc', 'text': 'Body', 'pages': [2]}
    await turn.record_output({'elements': [document('doc', 'Plan'), element]})
    source = turn.citations.sources['text']
    metadata = source['metadata'][0]
    assert metadata.get('granularity') == ('document' if kind == 'document-text' else None)
    assert metadata['page'] == 1


# [Gradient] Files the sandbox delivered: references to objects of the turn's thread.
FILE_OBJECT, PAGE_OBJECT = 'a' * 32, 'b' * 32


@pytest.mark.asyncio
@pytest.mark.parametrize('branch', [False, True])
async def test_a_delivered_workspace_file_is_attached_without_copying_bytes(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, branch: bool
) -> None:
    # Neither the file nor its pages enter OWUI Files: the message names the thread's objects.
    inserted = AsyncMock()
    monkeypatch.setattr(agent_v2.Files, 'insert_new_file', inserted)
    workspace = {
        'type': 'sandbox-file',
        'id': uuid4().hex,
        'name': 'begroting.xlsx',
        'file': {
            'id': FILE_OBJECT,
            'media_type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'size': 4,
            'sha256': 'a' * 64,
        },
        'pages': [{'id': PAGE_OBJECT, 'media_type': 'image/png', 'sha256': 'b' * 64, 'size': 8}],
        'version': 2,
        'edits': uuid4().hex,
    }
    if branch:
        await chat.turn('first', 'parent')
        await chat.turn('second', 'old-answer', 'parent')
        assert chat.bookmark('parent')['position'] < len(chat.api.chat.threads['thr-1']['events'])
    chat.api.chat.turns = [[found(workspace), answered('Klaar.')]]
    await chat.turn('Maak een begroting', 'a1', 'parent' if branch else None)
    assert chat.bookmark('a1')['thread_id'] == ('thr-2' if branch else 'thr-1')
    inserted.assert_not_awaited()
    (event,) = [event['data'] for event in chat.socket if event['type'] == 'chat:message:files']
    assert event == {
        'files': [
            {
                'type': 'workspace',
                'name': workspace['name'],
                'content_type': workspace['file']['media_type'],
                'size': 4,
                'thread_id': chat.bookmark('a1')['thread_id'],
                'element_id': workspace['id'],
                'object_id': FILE_OBJECT,
                'pages': [PAGE_OBJECT],
                'version': 2,
                'edits': workspace['edits'],
            }
        ]
    }


@pytest.mark.asyncio
async def test_a_delivered_file_naming_no_object_is_left_out(chat: Chat) -> None:
    workspace = {
        'type': 'sandbox-file',
        'id': uuid4().hex,
        'name': 'deck.pptx',
        'file': {'id': 'owner/workspace/deck.pptx', 'media_type': 'application/octet-stream', 'size': 42},
        'pages': [],
        'version': 1,
    }
    chat.api.chat.turns = [[found(workspace), answered('Done')]]
    await chat.turn('make a deck', 'a1')
    assert not [event for event in chat.socket if event['type'] in ('files', 'chat:message:files')]


@pytest.mark.asyncio
@pytest.mark.parametrize('workspace', [False, True])
@pytest.mark.parametrize('allowed', [False, True])
@pytest.mark.parametrize('offered', [False, True])
async def test_the_workspace_switch_is_sent_only_where_the_platform_offers_a_sandbox(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, workspace: bool, allowed: bool, offered: bool
) -> None:
    monkeypatch.setattr(agent_v2, '_sandbox_offered', AsyncMock(return_value=offered))
    monkeypatch.setattr(agent_v2, '_sandbox_allowed', AsyncMock(return_value=allowed))
    await chat.turn('question', 'a1', features={'workspace': workspace})
    tools = chat.mutations()[-1][1]['input']['tools']
    if offered:
        assert tools == {**WEB_SEARCH_OFF, 'workspace_task': 'auto' if workspace and allowed else 'off'}
    else:
        assert tools == WEB_SEARCH_OFF


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('enabled', 'role', 'permitted', 'allowed'),
    [
        (False, 'admin', True, False),
        (True, 'admin', False, False),
        (True, 'user', True, True),
        (True, 'user', False, False),
        (True, None, True, False),
    ],
    ids=['tenant-off', 'admin', 'user-permitted', 'user-denied', 'unknown-user'],
)
async def test_sandbox_allowed_needs_the_tenant_setting_and_the_users_permission(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, role: str | None, permitted: bool, allowed: bool
) -> None:
    async def config_get(key: str, default=None):
        return {'sandbox.enable': enabled, 'user.permissions': {}}.get(key, default)

    user = SimpleNamespace(id='u1', role=role) if role else None
    monkeypatch.setattr(agent_v2.Config, 'get', config_get)
    monkeypatch.setattr(agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=user))
    permission = AsyncMock(return_value=permitted)
    monkeypatch.setattr(agent_v2, 'has_permission', permission)
    assert await agent_v2._sandbox_allowed('u1') is allowed
    if enabled and role:
        assert permission.await_args.args[1] == 'features.sandbox'


def test_an_original_workspace_attachment_has_no_parent():
    attachment = sandbox_files.delivered_file(
        {
            'id': 'original',
            'name': 'deck.pptx',
            'file': {'id': FILE_OBJECT, 'media_type': 'application/octet-stream', 'size': 1},
            'pages': [],
            'version': 1,
        },
        'thread',
    )
    assert attachment['edits'] is None


@pytest.mark.asyncio
async def test_a_subagents_tool_calls_show_as_statuses_by_their_own_ids(declared: Chat) -> None:
    child = 'root/delegate_task#0@2'
    path = {'path': 'argument.path'}
    writing = {
        'running': {'template': 'Writing {{path}}...', 'params': path},
        'done': {'template': 'Wrote {{path}}', 'params': path},
    }
    agent_v2.TOOL_STATUS_CACHE['statuses'] = {**STATUSES, 'write_file': writing}
    _, payload = call('write_file', path='/workspace/deck.html', content='x')
    declared.api.chat.turns = [
        [
            call('delegate_task', brief='b', language='nl'),
            (f'model_output@{child}', payload),
            (f'tool_output@{child}', {'call_id': 'c1', 'text': 'ok'}),
            ('tool_output', {'call_id': 'c1', 'error': 'no file'}),
            ('model_output', {'content': 'Helaas.'}),
        ]
    ]

    chunks = await declared.turn('Maak een deck', 'a1')

    shown = [(status['call_id'], status['description'], status['done']) for status in statuses(declared)]
    assert (f'{child}:c1', 'Writing {{path}}...', False) in shown
    assert (f'{child}:c1', 'Wrote {{path}}', True) in shown
    assert [call_id for call_id, _, done in shown if done].count('c1') == 1
    assert content(chunks).endswith('Helaas.')


@pytest.mark.asyncio
async def test_a_workspace_task_rolls_its_steps_into_its_own_line(declared: Chat) -> None:
    child = 'root/workspace_task#0@2'
    agent_v2.TOOL_STATUS_CACHE['statuses'] = {
        **STATUSES,
        'workspace_task': {'running': {'template': 'Working...', 'params': {}}},
        'bash': {
            'running': {
                'template': '{{description}}...',
                'params': {'description': 'argument.description'},
            }
        },
    }
    _, first = call('bash', description='Grafiek maken', command='python a.py')
    _, second = call('bash', description='Docx bouwen', command='python b.py')
    declared.api.chat.turns = [
        [
            call('workspace_task', task='t', language='nl'),
            (f'model_output@{child}', first),
            (f'tool_output@{child}', {'call_id': 'c1', 'text': 'ok'}),
            (f'model_output@{child}', second),
            (f'tool_output@{child}', {'call_id': 'c1', 'text': 'ok'}),
            ('tool_output', {'call_id': 'c1', 'text': 'Delivered.'}),
            ('model_output', {'content': 'Klaar.'}),
        ]
    ]

    await declared.turn('Maak een grafiek', 'a1')

    shown = [(s['call_id'], s['description'], s['done']) for s in statuses(declared)]
    assert {call_id for call_id, _, _ in shown} == {'c1'}
    assert [description for _, description, _ in shown] == [
        'Working...',
        'Working...',
        'Working...',
        'Worked in the sandbox for {{duration}}',
    ]
    steps = [s['step']['description'] for s in statuses(declared) if 'step' in s]
    assert steps == ['Grafiek maken', 'Docx bouwen']
    running = [s for s in statuses(declared) if not s['done']]
    assert [s['steps'] for s in running] == [0, 1, 2]
    assert len({s['started_at'] for s in running}) == 1
    (worked,) = [s for s in statuses(declared) if s['done']]
    assert 'step' not in worked
    assert worked['duration']
    (summary,) = [e['data'] for e in declared.socket if e['type'] == 'status' and e['data'].get('action') == 'summary']
    assert summary['description'].startswith('1 tool ')


@pytest.mark.asyncio
async def test_a_note_on_a_delivered_file_cites_that_file_for_the_panel(chat: Chat) -> None:
    workspace = {
        'type': 'sandbox-file',
        'id': 'chart-element',
        'name': 'chart.png',
        'file': {'id': FILE_OBJECT, 'media_type': 'image/png', 'size': 4, 'sha256': 'a' * 64},
        'pages': [],
        'version': 1,
    }
    note = {
        'type': 'file-note',
        'id': 'chart-element:note',
        'ref': 'chart-element',
        'name': 'chart.png',
        'text': 'A chart.',
    }
    chat.api.chat.turns = [[found(workspace, note), answered('Hier is de grafiek', cited(18, 'chart-element:note'))]]

    assert content(await chat.turn('Maak een grafiek', 'a1')) == 'Hier is de grafiek [1]'

    source = next(event['data'] for event in chat.socket if event['type'] == 'source')
    assert source['source']['name'] == 'chart.png'
    assert source['source']['delivered_file']['element_id'] == 'chart-element'
    assert source['source']['delivered_file']['type'] == 'workspace'
    assert source['source']['delivered_file']['object_id'] == FILE_OBJECT


@pytest.mark.parametrize(
    'arguments,expected',
    [
        (
            {'documents': ['d1', 'd2', 'd3', 'd4', 'd5'], 'earlier_files': ['f1']},
            {
                'description': 'Working in the sandbox with {{documents}} and {{files}}...',
                'documents': 'Budget, Minutes, Plan +2',
                'files': 'chart.html',
            },
        ),
        (
            {'documents': ['d1', 'd2', 'd3']},
            {'description': 'Working in the sandbox with {{documents}}...', 'documents': 'Budget, Minutes, Plan'},
        ),
        ({'earlier_files': ['f1']}, {'description': 'Working in the sandbox with {{files}}...', 'files': 'chart.html'}),
        ({}, {'description': 'Working in the sandbox...'}),
    ],
)
def test_workspace_status_lists_three_names_then_counts_the_rest(arguments, expected):
    turn = agent_v2.AgentTurn(None, {}, 'owui:user:alice')
    titles = ['Budget', 'Minutes', 'Plan', 'Roadmap', 'Report']
    turn.elements = {f'd{i + 1}': {'title': title} for i, title in enumerate(titles)} | {'f1': {'name': 'chart.html'}}
    turn.tool_statuses = {
        'workspace_task': {
            'running': {
                'template': 'Working in the sandbox with {{documents}} and {{files}}...',
                'fallback': [
                    'Working in the sandbox with {{documents}}...',
                    'Working in the sandbox with {{files}}...',
                    'Working in the sandbox...',
                ],
                'params': {'documents': 'element.documents.title', 'files': 'element.earlier_files.name'},
            }
        }
    }
    assert turn.tool_status('workspace_task', arguments) == {'action': 'workspace_task', **expected}


@pytest.mark.parametrize(
    'name,shown',
    [
        ('report\u202excod.exe', 'reportxcod.exe'),
        ('deck\u2066.pptx\u2069', 'deck.pptx'),
        ('zero\u200bwidth.csv', 'zerowidth.csv'),
        ('../notes\\a.txt', '.._notes_a.txt'),
        ('\u202e\x07 ', 'file'),
    ],
)
def test_delivered_file_names_lose_hidden_characters(name, shown):
    element = {
        'id': 'e',
        'name': name,
        'file': {'id': FILE_OBJECT, 'media_type': 'text/plain', 'size': 1},
        'pages': [],
        'version': 1,
    }
    assert sandbox_files.delivered_file(element, 'thread')['name'] == shown


def usage(prompt: int, completion: int) -> dict[str, int]:
    return {'prompt_tokens': prompt, 'completion_tokens': completion, 'total_tokens': prompt + completion}


@pytest.mark.asyncio
async def test_a_turn_ends_with_one_usage_chunk_summed_over_its_model_calls(chat: Chat) -> None:
    calls = {'content': '', 'tool_calls': [{'id': 'c1', 'name': 'search', 'arguments': {}}], 'usage': usage(100, 10)}
    chat.api.chat.turns = [
        [
            ('model_output', calls),
            ('tool_output', {'call_id': 'c1'}),
            ('model_output', {'content': 'Answer', 'usage': usage(250, 40)}),
        ]
    ]
    chunks = await chat.turn('question', 'a1')
    assert [chunk for chunk in chunks if 'usage' in chunk] == [
        {'object': 'chat.completion.chunk', 'choices': [], 'usage': usage(350, 50)}
    ]
    assert chunks[-1] == {'object': 'chat.completion.chunk', 'choices': [], 'usage': usage(350, 50)}
    assert content(chunks).endswith('Answer')


@pytest.mark.asyncio
async def test_a_turn_without_reported_usage_sends_no_usage_chunk(chat: Chat) -> None:
    chunks = await chat.turn('question', 'a1')
    assert not [chunk for chunk in chunks if 'usage' in chunk]


@pytest.mark.asyncio
async def test_sub_agent_calls_count_and_a_call_without_usage_adds_nothing() -> None:
    turn = agent_v2.AgentTurn(AsyncMock(), {}, 'owui:user:alice')
    turn.emitter = AsyncMock()
    async with asyncio.timeout(2):
        await render(
            turn, ChatEvent('model_output', {'stream': 'sub:1', 'payload': {'content': '', 'usage': usage(30, 5)}})
        )
        await render(turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': 'A', 'usage': None}}))
        await render(
            turn, ChatEvent('model_output', {'stream': 'root', 'payload': {'content': 'B', 'usage': usage(70, 15)}})
        )
        ended = await render(turn, ChatEvent('status', {'state': 'finished', 'position': 3}))
    assert ended[-1]['usage'] == usage(100, 20)


@pytest.mark.asyncio
async def test_non_streaming_returns_the_summed_usage(chat: Chat) -> None:
    chat.api.chat.turns = [[('model_output', {'content': 'Answer', 'usage': usage(12, 3)})]]
    result = await chat.response('question', 'a1', stream=False)
    assert result['choices'][0]['message']['content'] == 'Answer'
    assert result['usage'] == usage(12, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize('early', [True, False])
@pytest.mark.parametrize('tracing', [True, False])
async def test_failure_diagnostics_use_the_logging_trace_context(
    chat: Chat,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stream: bool,
    early: bool,
    tracing: bool,
) -> None:
    private = 'Fictional private prompt and cedar-secret.pdf'
    if early:
        fail_turns(
            chat,
            monkeypatch,
            httpx.Response(
                500,
                json={'code': 'upstream_error', 'detail': private},
                headers={'Content-Type': 'application/problem+json'},
            ),
        )
    else:
        chat.api.chat.turns = [[('error', {'code': 'upstream_error', 'detail': private})]]
    span_context = trace.SpanContext(
        trace_id=0x1234567890ABCDEF1234567890ABCDEF if tracing else 0,
        span_id=0x1234567890ABCDEF if tracing else 0,
        is_remote=False,
    )
    with trace.use_span(trace.NonRecordingSpan(span_context)), caplog.at_level('WARNING', logger=agent_v2.log.name):
        if stream:
            payload = (await chat.turn(private, 'fictional-answer', trace_id='untrusted-metadata'))[-1]
        else:
            response = await chat.response(private, 'fictional-answer', stream=False, trace_id='untrusted-metadata')
            assert isinstance(response, JSONResponse) and response.status_code == 502
            payload = json.loads(response.body)
    expected = {'status': 502}
    if early:
        expected['upstream_status'] = 500
    if tracing:
        expected['trace_id'] = trace.format_trace_id(span_context.trace_id)
    assert payload == agent_v2._error('upstream_error', diagnostics=expected)
    [record] = failures(caplog)
    assert record.trace_id == expected.get('trace_id')
    assert private not in json.dumps(payload) and private not in caplog.text
    assert 'untrusted-metadata' not in json.dumps(payload)


# [Gradient] The selection belongs to one input; the platform checks consent live.
TOOL_SOURCE = '00000000-0000-4000-8000-000000000001'


@pytest.mark.asyncio
async def test_tool_source_selection_on_open_and_later_inputs(chat: Chat) -> None:
    for index, selection in enumerate(([TOOL_SOURCE], [str(uuid4())], []), 1):
        chunks = await chat.turn(
            'question', f'a{index}', f'a{index - 1}' if index > 1 else None, features={'tool_source_ids': selection}
        )
        assert not any('error' in chunk for chunk in chunks)
        path, body = chat.mutations()[-1]
        assert path == ('/v1/chat/threads' if index == 1 else '/v1/chat/threads/thr-1/inputs')
        assert body['input'].get('tool_source_ids', []) == selection
        assert ('tool_source_ids' in body['input']) == bool(selection)
        assert 'messages' not in body and body['input']['text'] == 'question'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'selection',
    [
        None,
        [],
        'bad',
        {},
        [1],
        [None],
        ['bad'],
        [TOOL_SOURCE, 'bad'],
        [TOOL_SOURCE, TOOL_SOURCE],
        [str(uuid4()) for _ in range(9)],
    ],
)
async def test_invalid_or_empty_tool_source_selection_is_dropped(chat: Chat, selection) -> None:
    chunks = await chat.turn('question', 'a1', features={'tool_source_ids': selection})
    assert not any('error' in chunk for chunk in chunks)
    assert 'tool_source_ids' not in chat.mutations()[-1][1]['input']


@pytest.mark.asyncio
@pytest.mark.parametrize('selection', [[TOOL_SOURCE], [], ['bad'], [TOOL_SOURCE] * 2])
@pytest.mark.parametrize('operation', ['regenerate_from', 'edit_from'])
async def test_regenerated_input_resends_only_valid_saved_tool_sources(monkeypatch, selection, operation):
    from unittest.mock import Mock

    monkeypatch.setattr(threads, 'enabled', lambda: True)
    monkeypatch.setattr(agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=SimpleNamespace(id='fictional-user')))
    monkeypatch.setattr(agent_v2, 'has_permission', AsyncMock(return_value=True))
    monkeypatch.setattr(agent_v2, '_web_search_allowed', AsyncMock(return_value=False))
    monkeypatch.setattr(agent_v2, '_documents_allowed', AsyncMock(return_value=False))
    saved = {'text': 'saved text', 'tool_source_ids': selection, 'tools': {'web_search': 'auto'}}
    events = AsyncMock(return_value=[{'position': 2, 'type': 'input', 'stream': 'root', 'payload': {'payload': saved}}])
    source = {'thread_id': 'fictional-thread', 'position': 2}
    metadata = {
        'user_id': 'fictional-user',
        'user_message': {operation: source},
        'features': {'tool_source_ids': [str(uuid4())]},
    }
    turn = SimpleNamespace(
        client=SimpleNamespace(chat_events=events), metadata=metadata, as_user='owui:user:fictional-user', run=Mock()
    )
    await agent_v2._sent(turn, 'edited text', metadata, agent='soev_react', model='llm')
    body = turn.run.call_args.args[0]
    assert body['input'].get('tool_source_ids') == ([TOOL_SOURCE] if selection == [TOOL_SOURCE] else None)
    assert body['input']['text'] == ('edited text' if operation == 'edit_from' else 'saved text')
    assert body['input']['tools']['web_search'] == 'off'
    assert body['input']['documents'] == 'off'
    assert saved['tool_source_ids'] == selection
    events.assert_awaited_once_with('fictional-thread', as_user='owui:user:fictional-user', after=1, through=2)


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_withdrawn_tool_source_consent_is_a_safe_translated_refusal(chat, monkeypatch, caplog, language):
    fail_turns(
        chat,
        monkeypatch,
        httpx.Response(
            404, json={'code': 'not_found', 'detail': TOOL_SOURCE}, headers={'Content-Type': 'application/problem+json'}
        ),
    )
    chunks = await chat.turn('question', 'a1', user_language=language, features={'tool_source_ids': [TOOL_SOURCE]})
    assert chat.status == 404
    assert chunks[-1] == agent_v2._error(
        'not_found', language=language, diagnostics={'status': 404, 'upstream_status': 404}
    )
    assert TOOL_SOURCE not in caplog.text and TOOL_SOURCE not in str(chunks)


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en-US', 'nl-NL'])
async def test_regenerate_with_withdrawn_consent_surfaces_platform_404(chat, monkeypatch, language):
    monkeypatch.setattr(threads, 'enabled', lambda: True)
    monkeypatch.setattr(agent_v2.Users, 'get_user_by_id', AsyncMock(return_value=SimpleNamespace(id='fictional-user')))
    monkeypatch.setattr(agent_v2, 'has_permission', AsyncMock(return_value=True))
    saved = {'text': 'saved question', 'tool_source_ids': [TOOL_SOURCE]}
    monkeypatch.setattr(
        SoevClient,
        'chat_events',
        AsyncMock(return_value=[{'position': 2, 'type': 'input', 'stream': 'root', 'payload': {'payload': saved}}]),
    )
    fail_turns(
        chat,
        monkeypatch,
        httpx.Response(
            404, json={'code': 'not_found', 'detail': TOOL_SOURCE}, headers={'Content-Type': 'application/problem+json'}
        ),
    )
    response = await agent_v2.call_agent_v2(
        {'stream': False},
        {
            'user_id': 'fictional-user',
            'user_language': language,
            'chat_id': 'fictional-chat',
            'new_thread': True,
            'user_message': {
                'content': 'browser question',
                'regenerate_from': {'thread_id': 'fictional-source', 'position': 2},
            },
            'features': {'tool_source_ids': []},
        },
        agent='test',
        organizations=SimpleNamespace(list=AsyncMock(return_value=[]), put=AsyncMock()),
    )
    assert isinstance(response, JSONResponse) and response.status_code == 404
    assert json.loads(response.body) == agent_v2._error(
        'not_found', language=language, diagnostics={'status': 404, 'upstream_status': 404}
    )
    assert chat.mutations()[-1][1]['input']['tool_source_ids'] == [TOOL_SOURCE]
