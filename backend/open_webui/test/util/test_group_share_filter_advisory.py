"""Groups closed to sharing are listed only for their members (GHSA-ph3r-m5hq-vj98)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from open_webui.models.groups import Group, GroupMember
from open_webui.routers import groups as groups_router


@pytest.mark.parametrize('caller,listed', [('member', ['closed']), ('outsider', [])])
@pytest.mark.asyncio
async def test_a_closed_group_is_listed_only_for_its_members(memory_db, caller, listed):
    # PostgreSQL reads the stored boolean as this text; SQLite needs the text itself to match the filter.
    memory_db.add(
        Group(
            id='closed',
            user_id='owner',
            name='closed',
            description='',
            data={'config': {'share': 'false'}},
            permissions={'workspace': {'models': True}},
            created_at=1,
            updated_at=1,
        )
    )
    memory_db.add(GroupMember(id='m1', group_id='closed', user_id='member', created_at=1, updated_at=1))
    await memory_db.commit()

    user = SimpleNamespace(id=caller, role='user')
    groups = await groups_router.get_groups(share=False, user=user, db=memory_db)

    assert [group.id for group in groups] == listed
