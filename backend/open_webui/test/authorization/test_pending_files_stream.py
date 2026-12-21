"""The pending-files feed of a knowledge base closes once its reader loses access."""

import asyncio

import pytest
from sqlalchemy import delete, update

from .test_matrix import seed_resource


@pytest.fixture
def feed(seeded, monkeypatch):
    from open_webui.models.files import FileModelResponse, Files

    seeded.run(seed_resource, seeded, 'knowledge')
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

    def events(principal, between_polls):
        async def wait(seconds, *args, **kwargs):
            if seconds == 3:
                await between_polls()
                seconds = 0
            return await sleep(seconds, *args, **kwargs)

        monkeypatch.setattr(asyncio, 'sleep', wait)
        polls.clear()
        response = seeded.client.get(
            '/api/v1/knowledge/target/files/pending', params={'stream': 'true'}, headers=seeded.headers(principal)
        )
        assert response.status_code == 200, response.text
        return [line for line in response.text.splitlines() if line.startswith('data: ')]

    return events


def test_the_feed_stops_when_the_readers_group_access_is_removed(seeded, feed):
    from open_webui.models.groups import GroupMember

    async def leave_readers_group():
        async with seeded.sessions() as db:
            await db.execute(delete(GroupMember).filter_by(group_id='readers', user_id='reader'))
            await db.commit()

    events = feed('reader', leave_readers_group)
    assert len(events) == 1
    assert 'upload-1' in events[0]


def test_the_feed_stops_when_the_account_is_deactivated(seeded, feed):
    from open_webui.models.users import User

    async def deactivate():
        async with seeded.sessions() as db:
            await db.execute(update(User).filter_by(id='reader').values(role='pending'))
            await db.commit()

    assert len(feed('reader', deactivate)) == 1


def test_the_feed_keeps_running_for_a_reader_who_keeps_access(seeded, feed):
    async def nothing():
        pass

    assert len(feed('reader', nothing)) == 6
