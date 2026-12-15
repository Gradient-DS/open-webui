"""Directory identifiers are confined to the authorized knowledge base."""

import pytest
from sqlalchemy.orm import Session

from .test_matrix import seed_resource


@pytest.fixture
def directories(seeded):
    from open_webui.models.knowledge import Knowledge, KnowledgeDirectory

    seeded.run(seed_resource, seeded, 'knowledge')
    with Session(seeded.engine) as db:
        db.add(Knowledge(id='hidden', user_id='outsider', name='Secret KB', description='', created_at=1, updated_at=1))
        db.flush()
        for key, kb in [('secret-dir', 'hidden'), ('own-dir', 'target')]:
            db.add(KnowledgeDirectory(id=key, knowledge_id=kb, name=key, user_id='owner', created_at=1, updated_at=1))
        db.commit()
    return seeded


@pytest.mark.parametrize(
    'method,path,body',
    [
        ('GET', '/api/v1/knowledge/target/files?directory_id=secret-dir', None),
        ('POST', '/api/v1/knowledge/target/dirs/create', {'name': 'injected', 'parent_id': 'secret-dir'}),
        ('POST', '/api/v1/knowledge/target/dirs/own-dir/update', {'parent_id': 'secret-dir'}),
        ('POST', '/api/v1/knowledge/target/file/add', {'file_id': 'missing', 'directory_id': 'secret-dir'}),
        ('POST', '/api/v1/knowledge/target/files/batch/add', [{'file_id': 'missing', 'directory_id': 'secret-dir'}]),
    ],
)
def test_other_collection_directory_is_refused(directories, method, path, body):
    response = directories.client.request(method, path, json=body, headers=directories.headers('writer'))
    assert response.status_code == 404, response.text
    assert 'secret-dir' not in response.text


def test_sql_breadcrumbs_stop_at_collection_boundary(directories):
    from open_webui.models.knowledge import KnowledgeDirectory, KnowledgeTable

    with Session(directories.engine) as db:
        db.get(KnowledgeDirectory, 'own-dir').parent_id = 'secret-dir'
        db.commit()

    async def verify():
        async with directories.sessions() as db:
            rows = await KnowledgeTable().get_directory_breadcrumbs('target', 'own-dir', db=db)
            assert [row.id for row in rows] == ['own-dir']
            assert await KnowledgeTable().get_directory_breadcrumbs('target', 'secret-dir', db=db) == []

    directories.run(verify)
