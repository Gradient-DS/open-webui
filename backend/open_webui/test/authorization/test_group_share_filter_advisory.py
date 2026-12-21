"""Groups closed to sharing are listed only for their members."""

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session


@pytest.mark.parametrize('principal,listed', [('reader', ['readers']), ('outsider', []), ('other_group', [])])
def test_a_closed_group_is_listed_only_for_its_members(seeded, principal, listed):
    from open_webui.models.groups import Group

    with Session(seeded.engine) as db:
        # PostgreSQL reads the stored boolean as this text; SQLite needs the text itself to match the filter.
        db.execute(update(Group).where(Group.id == 'readers').values(data={'config': {'share': 'false'}}))
        db.commit()

    response = seeded.client.get('/api/v1/groups/', params={'share': 'false'}, headers=seeded.headers(principal))

    assert response.status_code == 200, response.text
    assert [group['id'] for group in response.json()] == listed
