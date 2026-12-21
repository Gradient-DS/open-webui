"""The pending-files feed of a knowledge base closes once its reader loses access (GHSA-xq59-mj6h-rmgr)."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import delete, update

from open_webui.models.access_grants import AccessGrants
from open_webui.models.files import FileModelResponse, Files
from open_webui.models.groups import Group, GroupMember
from open_webui.models.knowledge import Knowledge
from open_webui.models.users import User, Users
from open_webui.routers import knowledge as knowledge_router


@pytest.fixture
def feed(memory_db, monkeypatch):
    polls = []

    async def pending(knowledge_id, db=None):
        polls.append(knowledge_id)
        # Bounded, so a feed that never rechecks access ends the test instead of hanging it.
        if len(polls) > 5:
            return []
        return [
            FileModelResponse(
                id=f'upload-{len(polls)}', user_id='owner', filename='new.txt', meta={}, created_at=1, updated_at=1
            )
        ]

    monkeypatch.setattr(Files, 'get_pending_files_for_knowledge', pending)
    sleep = asyncio.sleep

    async def events(between_polls):
        memory_db.add(
            User(
                id='reader',
                name='reader',
                email='r@acl.invalid',
                role='user',
                created_at=1,
                updated_at=1,
                last_active_at=1,
            )
        )
        memory_db.add(Knowledge(id='target', user_id='owner', name='kb', description='', created_at=1, updated_at=1))
        memory_db.add(Group(id='readers', user_id='owner', name='readers', description='', created_at=1, updated_at=1))
        memory_db.add(GroupMember(id='m', group_id='readers', user_id='reader', created_at=1, updated_at=1))
        await memory_db.commit()
        await AccessGrants.set_access_grants(
            'knowledge', 'target', [{'principal_type': 'group', 'principal_id': 'readers', 'permission': 'read'}]
        )

        async def wait(seconds, *args, **kwargs):
            if seconds == 3:
                await between_polls()
                seconds = 0
            return await sleep(seconds, *args, **kwargs)

        monkeypatch.setattr(asyncio, 'sleep', wait)
        reader = await Users.get_user_by_id('reader')
        response = await knowledge_router.get_pending_knowledge_files('target', stream=True, user=reader, db=memory_db)
        return [chunk async for chunk in response.body_iterator]

    return events


@pytest.mark.asyncio
async def test_the_feed_stops_when_the_readers_group_access_is_removed(memory_db, feed):
    async def leave_readers_group():
        await memory_db.execute(delete(GroupMember).filter_by(group_id='readers', user_id='reader'))
        await memory_db.commit()

    events = await feed(leave_readers_group)
    assert len(events) == 1
    assert 'upload-1' in events[0]


@pytest.mark.asyncio
async def test_the_feed_stops_when_the_account_is_deactivated(memory_db, feed):
    async def deactivate():
        await memory_db.execute(update(User).filter_by(id='reader').values(role='pending'))
        await memory_db.commit()

    assert len(await feed(deactivate)) == 1


@pytest.mark.asyncio
async def test_the_feed_keeps_running_for_a_reader_who_keeps_access(feed):
    async def nothing():
        pass

    assert len(await feed(nothing)) == 6
