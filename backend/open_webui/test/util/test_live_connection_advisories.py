"""Live (Socket.IO) connections follow the same switches, permissions and access as the routes."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import socketio

from open_webui.models.access_grants import AccessGrants
from open_webui.models.groups import Group, GroupMember
from open_webui.models.notes import Note
from open_webui.models.users import User
from open_webui.socket import main as socket_main
from open_webui.socket.utils import YdocManager
from open_webui.utils.auth import create_token

NOTE_ROOMS = ('note:target', 'doc_note:target')
PEOPLE = ('admin', 'owner', 'reader', 'writer', 'outsider')
NOTE_GRANTS = [
    {'principal_type': 'group', 'principal_id': 'readers', 'permission': 'read'},
    {'principal_type': 'user', 'principal_id': 'writer', 'permission': 'read'},
    {'principal_type': 'user', 'principal_id': 'writer', 'permission': 'write'},
]


@pytest_asyncio.fixture
async def sockets(memory_db, monkeypatch):
    manager = socketio.AsyncManager()
    manager.set_server(socket_main.sio)
    manager.initialize()
    monkeypatch.setattr(socket_main.sio, 'manager', manager)
    pool = {}
    monkeypatch.setattr(socket_main, 'SESSION_POOL', pool)
    monkeypatch.setattr(socket_main, 'REDIS', None)
    sent = []

    async def emit(event, data, room=None, to=None, skip_sid=None, **kwargs):
        target = room or to
        sent.append((event, data, target, set(socket_main.get_session_ids_from_room(target)) - {skip_sid}))

    monkeypatch.setattr(socket_main.sio, 'emit', emit)
    monkeypatch.setattr(socket_main.sio, 'get_environ', lambda sid: {})
    monkeypatch.setattr(socket_main, 'YDOC_MANAGER', YdocManager(redis=None, redis_key_prefix='test'))
    monkeypatch.setattr(socket_main, 'stop_item_tasks', AsyncMock())
    monkeypatch.setattr(socket_main, 'create_task', AsyncMock())

    for person in PEOPLE:
        memory_db.add(
            User(
                id=person,
                name=person,
                email=f'{person}@acl.invalid',
                role='admin' if person == 'admin' else 'user',
                created_at=1,
                updated_at=1,
                last_active_at=1,
            )
        )
    memory_db.add(Group(id='readers', user_id='owner', name='readers', description='', created_at=1, updated_at=1))
    memory_db.add(GroupMember(id='m', group_id='readers', user_id='reader', created_at=1, updated_at=1))
    memory_db.add(Note(id='target', user_id='owner', title='original', data={}, created_at=1, updated_at=1))
    await memory_db.commit()
    await AccessGrants.set_access_grants('note', 'target', NOTE_GRANTS)

    async def connect(person, pooled=True):
        sid = await manager.connect(f'eio-{person}-{len(pool)}', '/')
        if pooled:
            pool[sid] = {'id': person, 'role': 'admin' if person == 'admin' else 'user'}
        return sid

    def token(person):
        return create_token({'id': person}, timedelta(minutes=5))

    async def open_note(person):
        sid = await connect(person)
        await socket_main.join_note(sid, {'note_id': 'target', 'auth': {'token': token(person)}})
        await socket_main.ydoc_document_join(sid, {'document_id': 'note:target'})
        return sid

    def rooms(sid):
        return set(socket_main.sio.rooms(sid))

    def members(room):
        return set(socket_main.get_session_ids_from_room(room))

    return SimpleNamespace(
        connect=connect, token=token, open_note=open_note, rooms=rooms, members=members, sent=sent, db=memory_db
    )


@pytest.mark.asyncio
async def test_only_note_documents_can_be_joined_or_updated(sockets):
    """GHSA-35jx-m99x-j9ww: a document id that is not a note cannot reach another user's running tasks."""
    sid = await sockets.connect('outsider')
    await socket_main.ydoc_document_join(sid, {'document_id': 'victim-chat'})
    assert 'doc_victim-chat' not in sockets.rooms(sid)
    assert sockets.sent == []

    # Even inside such a room an update cannot reach another user's chat tasks.
    await socket_main.sio.enter_room(sid, 'doc_victim-chat')
    await socket_main.yjs_document_update(sid, {'document_id': 'victim-chat', 'update': [1], 'data': {'md': 'x'}})
    socket_main.stop_item_tasks.assert_not_awaited()
    assert sockets.sent == []


@pytest.mark.asyncio
async def test_a_note_document_still_opens_for_its_readers_and_saves_for_its_writers(sockets):
    reader = await sockets.open_note('reader')
    writer = await sockets.open_note('writer')
    assert all(room in sockets.rooms(reader) for room in NOTE_ROOMS)

    await socket_main.yjs_document_update(reader, {'document_id': 'note:target', 'update': [1]})
    socket_main.stop_item_tasks.assert_not_awaited()
    await socket_main.yjs_document_update(writer, {'document_id': 'note:target', 'update': [1]})
    socket_main.stop_item_tasks.assert_awaited_once()
