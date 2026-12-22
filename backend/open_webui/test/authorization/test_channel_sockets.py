"""Channel rooms follow the Channels switch, the user's permission and the channel's current access."""

from itertools import count
from unittest.mock import AsyncMock

import pytest
from open_webui.socket import main as socket_main
from sqlalchemy.orm import Session

from .conftest import deny_feature, set_config
from .test_matrix import GRANTS, seed_resource
from .test_note_sockets import sockets  # noqa: F401

ROOM = 'channel:target'
WRITERS_ONLY = [grant for grant in GRANTS if grant['principal_id'] == 'writers']


@pytest.fixture
def channel(seeded, sockets, monkeypatch):
    monkeypatch.setattr(socket_main.sio, 'save_session', AsyncMock())
    monkeypatch.setattr(socket_main.sio, 'get_environ', lambda sid: {})
    seeded.run(seed_resource, seeded, 'channel')
    serial = count()

    def sign_in(principal):
        # A user may hold several connections; each needs its own transport id.
        sid = seeded.run(socket_main.sio.manager.connect, f'eio-{principal}-{next(serial)}', '/')
        seeded.run(socket_main.user_join, sid, {'auth': {'token': sockets.token(principal)}})
        return sid

    sockets.sign_in = sign_in
    return sockets


def test_a_new_connection_joins_channels_only_while_the_feature_is_permitted(seeded, channel):
    allowed = channel.sign_in('reader')
    assert channel.members(ROOM) == {allowed}

    deny_feature(seeded, 'channels')
    denied = channel.sign_in('reader')
    seeded.run(socket_main.join_channel, denied, {'auth': {'token': channel.token('reader')}})
    seeded.run(socket_main.enter_room_for_users, 'channel:new', ['reader'])
    assert denied not in channel.members(ROOM)
    assert channel.members('channel:new') == set()


def test_no_connection_joins_channels_while_channels_is_off(seeded, channel):
    set_config(seeded, 'channels.enable', False)
    sid = channel.sign_in('reader')
    seeded.run(socket_main.join_channel, sid, {'auth': {'token': channel.token('reader')}})
    assert channel.members(ROOM) == set()


def test_join_channels_needs_the_sockets_own_session(seeded, channel):
    unsigned = channel.connect('reader', pooled=False)
    seeded.run(socket_main.join_channel, unsigned, {'auth': {'token': channel.token('reader')}})
    other_account = channel.sign_in('outsider')
    seeded.run(socket_main.join_channel, other_account, {'auth': {'token': channel.token('reader')}})
    assert channel.members(ROOM) == set()


def test_signing_in_as_someone_else_leaves_the_previous_users_rooms(seeded, channel):
    sid = channel.sign_in('reader')
    assert ROOM in socket_main.sio.rooms(sid)
    seeded.run(socket_main.user_join, sid, {'auth': {'token': channel.token('outsider')}})
    assert set(socket_main.sio.rooms(sid)) == {sid, 'user:outsider'}


def test_narrowing_a_channels_grants_evicts_readers_who_lost_access(seeded, channel):
    owner, reader, writer = (channel.sign_in(name) for name in ('owner', 'reader', 'writer'))
    assert channel.members(ROOM) == {owner, reader, writer}
    response = seeded.client.post(
        '/api/v1/channels/target/update',
        headers=seeded.headers('owner'),
        json={'name': 'original', 'access_grants': WRITERS_ONLY},
    )
    assert response.status_code == 200, response.text
    assert channel.members(ROOM) == {owner, writer}


def test_deleting_a_channel_empties_its_room(seeded, channel):
    channel.sign_in('reader')
    response = seeded.client.delete('/api/v1/channels/target/delete', headers=seeded.headers('owner'))
    assert response.status_code == 200, response.text
    assert channel.members(ROOM) == set()


def test_removing_a_member_from_a_group_channel_takes_their_connections_out(seeded, channel):
    from open_webui.models.channels import Channel, ChannelMember

    with Session(seeded.engine) as db:
        db.add(Channel(id='team', user_id='owner', name='team', type='group', created_at=1, updated_at=1))
        for member in ('owner', 'reader'):
            db.add(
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
        db.commit()
    owner, reader = channel.sign_in('owner'), channel.sign_in('reader')
    assert channel.members('channel:team') == {owner, reader}
    response = seeded.client.post(
        '/api/v1/channels/team/update/members/remove', headers=seeded.headers('owner'), json={'user_ids': ['reader']}
    )
    assert response.status_code == 200, response.text
    assert channel.members('channel:team') == {owner}


def test_leaving_a_group_reconnects_the_users_live_connections(seeded, channel, monkeypatch):
    from open_webui.routers import groups as groups_router
    from open_webui.soev import group_sync
    from open_webui.soev.groups import SoevGroupTable

    for name in ('narrow', 'publish', 'narrow_admin'):
        monkeypatch.setattr(group_sync, name, AsyncMock())
    monkeypatch.setattr(groups_router, 'Groups', SoevGroupTable())
    closed = []

    async def disconnect(sid):
        closed.append(sid)

    monkeypatch.setattr(socket_main.sio, 'disconnect', disconnect)
    reader, writer = channel.sign_in('reader'), channel.sign_in('writer')
    response = seeded.client.post(
        '/api/v1/groups/id/readers/users/remove', headers=seeded.headers('admin'), json={'user_ids': ['reader']}
    )
    assert response.status_code == 200, response.text
    assert closed == [reader]

    response = seeded.client.delete('/api/v1/groups/id/writers/delete', headers=seeded.headers('admin'))
    assert response.status_code == 200, response.text
    assert closed == [reader, writer]
