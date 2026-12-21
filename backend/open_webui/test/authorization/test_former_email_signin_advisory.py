"""Sign-in by email finds the account by its current address, never by a former one."""

import pytest
from sqlalchemy.orm import Session


@pytest.mark.parametrize(
    'email,signed_in', [('former@acl.invalid', None), ('owner@acl.invalid', 'owner'), ('Owner@ACL.invalid', 'owner')]
)
def test_only_the_current_address_signs_in_to_a_renamed_account(seeded, email, signed_in):
    from open_webui.models.auths import Auth, Auths

    with Session(seeded.engine) as db:
        # The login record still carries the address the account had before it was renamed.
        db.add(Auth(id='owner', email='former@acl.invalid', password='', active=True))
        db.commit()

    user = seeded.run(Auths.authenticate_user_by_email, email)

    assert (user.id if user else None) == signed_in
