"""The chat's calendar tools follow the caller's current access to the event's calendar."""

import json

import pytest
from sqlalchemy.orm import Session

REQUEST = object()


def seed_event(seeded, grants):
    from open_webui.models.access_grants import AccessGrants
    from open_webui.models.calendar import Calendar, CalendarEvent

    with Session(seeded.engine) as db:
        db.add(Calendar(id='target', user_id='owner', name='original', created_at=1, updated_at=1))
        db.add(
            CalendarEvent(
                id='event',
                calendar_id='target',
                user_id='writer',
                title='original',
                start_at=1,
                created_at=1,
                updated_at=1,
            )
        )
        db.commit()
    seeded.run(AccessGrants.set_access_grants, 'calendar', 'target', grants)


def stored(seeded):
    from open_webui.models.calendar import CalendarEvent

    with Session(seeded.engine) as db:
        return db.get(CalendarEvent, 'event')


WRITE = [{'principal_type': 'user', 'principal_id': 'writer', 'permission': 'write'}]
READ = [{'principal_type': 'user', 'principal_id': 'writer', 'permission': 'read'}]


@pytest.mark.parametrize('grants', ([], READ))
def test_a_former_collaborator_cannot_change_or_delete_their_event(seeded, grants):
    from open_webui.tools import builtin

    seed_event(seeded, grants)
    user = {'id': 'writer', 'role': 'user'}

    updated = seeded.run(
        lambda: builtin.update_calendar_event('event', title='changed', __request__=REQUEST, __user__=user)
    )
    deleted = seeded.run(lambda: builtin.delete_calendar_event('event', __request__=REQUEST, __user__=user))

    assert json.loads(updated) == {'error': 'Access denied'}
    assert json.loads(deleted) == {'error': 'Access denied'}
    assert stored(seeded).title == 'original'


@pytest.mark.parametrize('user', ({'id': 'writer', 'role': 'user'}, {'id': 'owner', 'role': 'user'}))
def test_a_collaborator_and_the_owner_still_change_and_delete_the_event(seeded, user):
    from open_webui.tools import builtin

    seed_event(seeded, WRITE)

    updated = seeded.run(
        lambda: builtin.update_calendar_event('event', title='changed', __request__=REQUEST, __user__=user)
    )
    assert json.loads(updated).get('status') == 'success', updated
    assert stored(seeded).title == 'changed'
    deleted = seeded.run(lambda: builtin.delete_calendar_event('event', __request__=REQUEST, __user__=user))
    assert json.loads(deleted).get('status') == 'success', deleted
    assert stored(seeded) is None
