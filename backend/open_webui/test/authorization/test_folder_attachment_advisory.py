"""A folder's editor attaches only what they can read themselves, never the rest of what its owner can."""

import pytest
from sqlalchemy.orm import Session

from .test_matrix import seed_resource

PRIVATE = [{'type': 'note', 'id': 'private-note'}, {'type': 'collection', 'id': 'private-kb'}]
ATTACHED = {'type': 'note', 'id': 'attached-note'}


@pytest.fixture
def shared_folder(seeded, monkeypatch):
    """The owner's folder, writable by `writer`, next to a note and a knowledge base only the owner can read."""
    from open_webui.models.folders import Folder
    from open_webui.models.knowledge import Knowledge
    from open_webui.models.notes import Note
    from open_webui.routers import folders

    # Without the platform every folder editor may add entries, which is the case this check has to hold for.
    monkeypatch.setattr(folders, 'configured', lambda: False)
    seeded.run(seed_resource, seeded, 'folder')
    with Session(seeded.engine) as db:
        for note_id in ('private-note', 'attached-note'):
            db.add(Note(id=note_id, user_id='owner', title=note_id, data={}, created_at=1, updated_at=1))
        db.add(Knowledge(id='private-kb', user_id='owner', name='kb', description='', created_at=1, updated_at=1))
        db.get(Folder, 'target').data = {'files': [ATTACHED]}
        db.commit()
    return seeded


def stored_files(seeded, folder_id='target'):
    from open_webui.models.folders import Folder

    with Session(seeded.engine) as db:
        return db.get(Folder, folder_id).data['files']


@pytest.mark.parametrize('entry', PRIVATE)
def test_an_editor_cannot_attach_what_only_the_owner_can_read(shared_folder, entry):
    response = shared_folder.client.post(
        '/api/v1/folders/target/update',
        json={'data': {'files': [ATTACHED, entry]}},
        headers=shared_folder.headers('writer'),
    )

    assert response.status_code == 403, response.text
    assert stored_files(shared_folder) == [ATTACHED]


@pytest.mark.parametrize('entry', PRIVATE)
def test_an_editor_cannot_attach_it_through_a_new_subfolder(shared_folder, entry):
    from sqlalchemy import select

    from open_webui.models.folders import Folder

    response = shared_folder.client.post(
        '/api/v1/folders/',
        json={'name': 'sub', 'parent_id': 'target', 'data': {'files': [entry]}},
        headers=shared_folder.headers('writer'),
    )

    assert response.status_code == 403, response.text
    with Session(shared_folder.engine) as db:
        assert list(db.scalars(select(Folder.id).where(Folder.parent_id == 'target'))) == []


def test_an_editor_keeps_and_removes_the_entries_the_owner_attached(shared_folder):
    headers = shared_folder.headers('writer')

    kept = shared_folder.client.post(
        '/api/v1/folders/target/update', json={'name': 'renamed', 'data': {'files': [ATTACHED]}}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    assert stored_files(shared_folder) == [ATTACHED]

    removed = shared_folder.client.post('/api/v1/folders/target/update', json={'data': {'files': []}}, headers=headers)
    assert removed.status_code == 200, removed.text
    assert stored_files(shared_folder) == []


def test_the_owner_still_attaches_their_own_items(shared_folder):
    response = shared_folder.client.post(
        '/api/v1/folders/target/update',
        json={'data': {'files': [ATTACHED, *PRIVATE]}},
        headers=shared_folder.headers('owner'),
    )

    assert response.status_code == 200, response.text
    assert stored_files(shared_folder) == [ATTACHED, *PRIVATE]
