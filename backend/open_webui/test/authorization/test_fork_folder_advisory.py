"""Forks must not add chats to folders after write access is revoked."""

import pytest
from sqlalchemy.orm import Session

from .test_matrix import seed_resource


@pytest.mark.parametrize('principal,folder_id', [('reader', None), ('writer', 'target')])
def test_fork_retains_only_a_writable_folder(seeded, principal, folder_id):
    from open_webui.models.chats import Chat

    seeded.run(seed_resource, seeded, 'folder')
    message = {'id': 'm1', 'parentId': None, 'childrenIds': [], 'role': 'user', 'content': 'hello'}
    with Session(seeded.engine) as db:
        db.add(
            Chat(
                id='source',
                user_id=principal,
                title='Source',
                folder_id='target',
                chat={'history': {'currentId': 'm1', 'messages': {'m1': message}}},
                meta={},
                created_at=1,
                updated_at=1,
            )
        )
        db.commit()
    response = seeded.client.post('/api/v1/chats/source/fork', json={}, headers=seeded.headers(principal))
    assert response.status_code == 200, response.text
    assert response.json()['folder_id'] == folder_id
