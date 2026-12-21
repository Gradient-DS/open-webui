"""Sign-in by email finds the account by its current address, never by a former one (GHSA-p6h7-mqq8-q966)."""

from __future__ import annotations

import pytest

from open_webui.models.auths import Auth, Auths
from open_webui.models.users import User


@pytest.mark.parametrize(
    'email,signed_in', [('former@acl.invalid', None), ('owner@acl.invalid', 'owner'), ('Owner@ACL.invalid', 'owner')]
)
@pytest.mark.asyncio
async def test_only_the_current_address_signs_in_to_a_renamed_account(memory_db, email, signed_in):
    memory_db.add(
        User(
            id='owner',
            name='owner',
            email='owner@acl.invalid',
            role='user',
            created_at=1,
            updated_at=1,
            last_active_at=1,
        )
    )
    # The login record still carries the address the account had before it was renamed.
    memory_db.add(Auth(id='owner', email='former@acl.invalid', password='', active=True))
    await memory_db.commit()

    user = await Auths.authenticate_user_by_email(email)

    assert (user.id if user else None) == signed_in
