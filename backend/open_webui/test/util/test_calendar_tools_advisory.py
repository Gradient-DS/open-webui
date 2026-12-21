"""The chat's calendar tools follow the caller's current access to the event's calendar (GHSA-8pg6-28mw-q5h7)."""

from __future__ import annotations

import json

import pytest

from open_webui.models.access_grants import AccessGrants
from open_webui.models.calendar import Calendar, CalendarEvent
from open_webui.tools import builtin

REQUEST = object()
WRITE = [{'principal_type': 'user', 'principal_id': 'writer', 'permission': 'write'}]
READ = [{'principal_type': 'user', 'principal_id': 'writer', 'permission': 'read'}]
# This version's update tool needs every stored field that may not be empty.
CHANGE = {'title': 'changed', 'start': '2026-04-20 09:00', 'all_day': False, 'is_cancelled': False}


async def seed_event(db, grants):
    db.add(Calendar(id='target', user_id='owner', name='original', created_at=1, updated_at=1))
    db.add(
        CalendarEvent(
            id='event', calendar_id='target', user_id='writer', title='original', start_at=1, created_at=1, updated_at=1
        )
    )
    await db.commit()
    await AccessGrants.set_access_grants('calendar', 'target', grants)


async def stored(db):
    db.expire_all()
    return await db.get(CalendarEvent, 'event')


@pytest.mark.parametrize('grants', ([], READ))
@pytest.mark.asyncio
async def test_a_former_collaborator_cannot_change_or_delete_their_event(memory_db, grants):
    await seed_event(memory_db, grants)
    user = {'id': 'writer', 'role': 'user'}

    updated = await builtin.update_calendar_event('event', **CHANGE, __request__=REQUEST, __user__=user)
    deleted = await builtin.delete_calendar_event('event', __request__=REQUEST, __user__=user)

    assert json.loads(updated) == {'error': 'Access denied'}
    assert json.loads(deleted) == {'error': 'Access denied'}
    assert (await stored(memory_db)).title == 'original'


@pytest.mark.parametrize('user', ({'id': 'writer', 'role': 'user'}, {'id': 'owner', 'role': 'user'}))
@pytest.mark.asyncio
async def test_a_collaborator_and_the_owner_still_change_and_delete_the_event(memory_db, user):
    await seed_event(memory_db, WRITE)

    updated = await builtin.update_calendar_event('event', **CHANGE, __request__=REQUEST, __user__=user)
    assert json.loads(updated).get('status') == 'success', updated
    assert (await stored(memory_db)).title == 'changed'
    deleted = await builtin.delete_calendar_event('event', __request__=REQUEST, __user__=user)
    assert json.loads(deleted).get('status') == 'success', deleted
    assert await stored(memory_db) is None
