"""Live (Socket.IO) connections follow the same switches, permissions and access as the routes."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import socketio
from fastapi import HTTPException

from open_webui.models.access_grants import AccessGrants
from open_webui.models.channels import Channel, ChannelForm, ChannelMember
from open_webui.models.config import Config
from open_webui.models.groups import Group, GroupMember, Groups
from open_webui.models.notes import Note, Notes
from open_webui.models.users import User
from open_webui.routers import channels as channels_router
from open_webui.routers import notes as notes_router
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
CHANNEL_ROOM = 'channel:target'
WRITER_ONLY = [grant for grant in NOTE_GRANTS if grant['principal_id'] == 'writer']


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

    # The settings an administrator edits.
    settings = {
        'channels.enable': True,
        'notes.enable': True,
        'user.permissions': {'features': {'channels': True, 'notes': True}},
    }

    async def setting(key, default=None):
        return settings.get(key, default)

    monkeypatch.setattr(Config, 'get', setting)
    for router in (channels_router, notes_router):
        monkeypatch.setattr(router, 'publish_event', AsyncMock())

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
    memory_db.add(
        Note(
            id='target',
            user_id='owner',
            title='original',
            data={'content': {'md': 'original'}},
            created_at=1,
            updated_at=1,
        )
    )
    memory_db.add(Channel(id='target', user_id='owner', name='original', created_at=1, updated_at=1))
    await memory_db.commit()
    await AccessGrants.set_access_grants('note', 'target', NOTE_GRANTS)
    await AccessGrants.set_access_grants('channel', 'target', NOTE_GRANTS)

    async def connect(person, pooled=True):
        sid = await manager.connect(f'eio-{person}-{len(pool)}', '/')
        if pooled:
            pool[sid] = {'id': person, 'role': 'admin' if person == 'admin' else 'user'}
        return sid

    def token(person):
        return create_token({'id': person}, timedelta(minutes=5))

    async def sign_in(person):
        # A user may hold several connections; each needs its own transport id.
        sid = await manager.connect(f'eio-{person}-signed-in-{len(pool)}', '/')
        await socket_main.user_join(sid, {'auth': {'token': token(person)}})
        return sid

    def deny(feature):
        settings['user.permissions'] = {'features': {**settings['user.permissions']['features'], feature: False}}

    async def open_note(person):
        sid = await connect(person)
        await socket_main.join_note(sid, {'note_id': 'target', 'auth': {'token': token(person)}})
        await socket_main.ydoc_document_join(sid, {'document_id': 'note:target'})
        return sid

    def rooms(sid):
        return set(socket_main.sio.rooms(sid))

    def members(room):
        return set(socket_main.get_session_ids_from_room(room))

    async def person(name):
        return await socket_main.Users.get_user_by_id(name)

    return SimpleNamespace(
        person=person,
        connect=connect,
        sign_in=sign_in,
        token=token,
        open_note=open_note,
        rooms=rooms,
        members=members,
        sent=sent,
        settings=settings,
        deny=deny,
        db=memory_db,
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


@pytest.mark.asyncio
async def test_a_new_connection_joins_channels_only_while_the_feature_is_permitted(sockets):
    """GHSA-5j82-qcv2-26x8: the permission an administrator sets decides, not the built-in default."""
    allowed = await sockets.sign_in('reader')
    assert sockets.members(CHANNEL_ROOM) == {allowed}

    sockets.deny('channels')
    denied = await sockets.sign_in('reader')
    await socket_main.join_channel(denied, {'auth': {'token': sockets.token('reader')}})
    await socket_main.enter_room_for_users('channel:new', ['reader'])
    assert denied not in sockets.members(CHANNEL_ROOM)
    assert sockets.members('channel:new') == set()


@pytest.mark.asyncio
async def test_no_connection_joins_channels_while_channels_is_off(sockets):
    sockets.settings['channels.enable'] = False
    for person in ('reader', 'owner'):
        sid = await sockets.sign_in(person)
        await socket_main.join_channel(sid, {'auth': {'token': sockets.token(person)}})
    assert sockets.members(CHANNEL_ROOM) == set()


async def refused_live(sockets, person) -> bool:
    """Open the note on a new connection and report whether every live path stayed closed."""
    sid = await sockets.open_note(person)
    return not any(room in sockets.rooms(sid) for room in NOTE_ROOMS)


@pytest.mark.asyncio
async def test_live_editing_needs_the_notes_permission(sockets):
    """GHSA-jw8r-x6r2-38v3: a user denied Notes cannot read or edit a shared note over a live connection."""
    writer = await sockets.open_note('writer')
    reader = await sockets.open_note('reader')
    sockets.deny('notes')
    assert await refused_live(sockets, 'reader')

    # Connections opened before the denial can no longer read state, save or broadcast.
    sockets.sent.clear()
    update = {'document_id': 'note:target', 'update': [1], 'data': {'content': {'md': 'changed'}}}
    await socket_main.yjs_document_update(writer, update)
    await socket_main.document_save_handler('note:target', update['data'], {'id': 'writer', 'role': 'user'})
    await socket_main.yjs_document_state(reader, {'document_id': 'note:target'})
    await socket_main.yjs_awareness_update(writer, {'document_id': 'note:target', 'update': [1]})
    assert sockets.sent == []
    socket_main.create_task.assert_not_awaited()
    assert (await Notes.get_note_by_id('target')).data == {'content': {'md': 'original'}}
    assert not any(room in sockets.rooms(reader) for room in NOTE_ROOMS)


@pytest.mark.asyncio
async def test_notes_turned_off_closes_live_editing_and_the_note_routes(sockets):
    """GHSA-7f97-6wqf-6hqp: with Notes off for the instance nobody reads or edits notes, live or by route."""
    owner = await sockets.open_note('owner')
    sockets.settings['notes.enable'] = False
    for person in ('reader', 'writer', 'admin'):
        assert await refused_live(sockets, person)

    sockets.sent.clear()
    update = {'document_id': 'note:target', 'update': [1], 'data': {'content': {'md': 'changed'}}}
    await socket_main.yjs_document_update(owner, update)
    assert sockets.sent == []
    socket_main.create_task.assert_not_awaited()

    with pytest.raises(HTTPException) as refused:
        await notes_router.require_notes_enabled()
    assert refused.value.status_code == 403
    assert all(
        dependency.dependency is notes_router.require_notes_enabled for dependency in notes_router.router.dependencies
    )
    assert notes_router.router.dependencies


@pytest.mark.asyncio
async def test_the_note_routes_answer_while_notes_is_on(sockets):
    assert await notes_router.require_notes_enabled() is None


@pytest.mark.asyncio
async def test_join_channels_and_join_note_need_the_connections_own_session(sockets):
    """GHSA-vv6c-whfg-7c7f: a token alone does not put another connection into a user's rooms."""
    unsigned = await sockets.connect('reader', pooled=False)
    other_account = await sockets.sign_in('outsider')
    for sid in (unsigned, other_account):
        await socket_main.join_channel(sid, {'auth': {'token': sockets.token('reader')}})
        await socket_main.join_note(sid, {'note_id': 'target', 'auth': {'token': sockets.token('reader')}})
    assert sockets.members(CHANNEL_ROOM) == set()
    assert sockets.members('note:target') == set()


@pytest.mark.asyncio
async def test_signing_in_as_someone_else_leaves_the_previous_users_rooms(sockets):
    sid = await sockets.sign_in('reader')
    assert CHANNEL_ROOM in sockets.rooms(sid)
    await socket_main.user_join(sid, {'auth': {'token': sockets.token('outsider')}})
    assert sockets.rooms(sid) == {sid, 'user:outsider'}


# GHSA-qvx5-rxp3-x99v: a connection that is already open loses a room when its user loses the access.


@pytest.mark.asyncio
async def test_unsharing_a_note_takes_readers_who_lost_access_out_of_its_rooms(sockets):
    owner, reader, writer = [await sockets.open_note(name) for name in ('owner', 'reader', 'writer')]
    await notes_router.update_note_access_by_id(
        None,
        'target',
        notes_router.NoteAccessGrantsForm(access_grants=WRITER_ONLY),
        user=await sockets.person('owner'),
        db=sockets.db,
    )
    for room in NOTE_ROOMS:
        assert sockets.members(room) == {owner, writer}
    assert reader not in await socket_main.YDOC_MANAGER.get_users('note:target')


@pytest.mark.asyncio
async def test_deleting_a_note_empties_its_rooms(sockets):
    for name in ('owner', 'reader'):
        await sockets.open_note(name)
    assert await notes_router.delete_note_by_id(None, 'target', user=await sockets.person('owner'), db=sockets.db)
    for room in NOTE_ROOMS:
        assert sockets.members(room) == set()


@pytest.mark.asyncio
async def test_state_and_awareness_recheck_access_removed_outside_the_note(sockets):
    reader = await sockets.open_note('reader')
    await sockets.db.execute(GroupMember.__table__.delete().where(GroupMember.user_id == 'reader'))
    await sockets.db.commit()
    sockets.sent.clear()
    await socket_main.yjs_awareness_update(reader, {'document_id': 'note:target', 'update': [1]})
    await socket_main.yjs_document_state(reader, {'document_id': 'note:target'})
    assert sockets.sent == []
    assert not any(room in sockets.rooms(reader) for room in NOTE_ROOMS)


@pytest.mark.asyncio
async def test_narrowing_a_channels_grants_takes_readers_who_lost_access_out_of_its_room(sockets):
    owner, reader, writer = [await sockets.sign_in(name) for name in ('owner', 'reader', 'writer')]
    assert sockets.members(CHANNEL_ROOM) == {owner, reader, writer}
    await channels_router.update_channel_by_id(
        None,
        'target',
        ChannelForm(name='original', access_grants=WRITER_ONLY),
        user=await sockets.person('owner'),
        db=sockets.db,
    )
    assert sockets.members(CHANNEL_ROOM) == {owner, writer}


@pytest.mark.asyncio
async def test_deleting_a_channel_empties_its_room(sockets):
    await sockets.sign_in('reader')
    assert await channels_router.delete_channel_by_id(None, 'target', user=await sockets.person('owner'), db=sockets.db)
    assert sockets.members(CHANNEL_ROOM) == set()


@pytest.mark.asyncio
async def test_removing_a_member_from_a_group_channel_takes_their_connections_out(sockets):
    sockets.db.add(Channel(id='team', user_id='owner', name='team', type='group', created_at=1, updated_at=1))
    for member in ('owner', 'reader'):
        sockets.db.add(
            ChannelMember(
                id=f'team-{member}',
                channel_id='team',
                user_id=member,
                is_active=True,
                is_channel_muted=False,
                is_channel_pinned=False,
                joined_at=1,
                created_at=1,
                updated_at=1,
            )
        )
    await sockets.db.commit()
    owner, reader = await sockets.sign_in('owner'), await sockets.sign_in('reader')
    assert sockets.members('channel:team') == {owner, reader}
    await channels_router.remove_members_by_id(
        None,
        'team',
        channels_router.RemoveMembersForm(user_ids=['reader']),
        user=await sockets.person('owner'),
        db=sockets.db,
    )
    assert sockets.members('channel:team') == {owner}


@pytest.mark.asyncio
async def test_leaving_a_group_reconnects_the_users_live_connections(sockets, monkeypatch):
    closed = []

    async def disconnect(sid):
        closed.append(sid)

    monkeypatch.setattr(socket_main.sio, 'disconnect', disconnect)
    reader, _ = await sockets.sign_in('reader'), await sockets.sign_in('writer')

    await Groups.remove_users_from_group('readers', ['writer'])
    assert closed == []
    await Groups.remove_users_from_group('readers', ['reader'])
    assert closed == [reader]

    await Groups.add_users_to_group('readers', ['reader'])
    closed.clear()
    assert await Groups.delete_group_by_id('readers')
    assert closed == [reader]
