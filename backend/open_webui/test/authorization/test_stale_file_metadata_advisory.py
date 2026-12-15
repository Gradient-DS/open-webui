"""A removed association cannot grant file access through cached metadata."""

import pytest
from sqlalchemy import delete

from .test_matrix import seed_resource


@pytest.mark.parametrize('permission,principal', [('read', 'reader'), ('write', 'writer')])
def test_removing_knowledge_file_revokes_cached_access(seeded, permission, principal):
    from open_webui.models.knowledge import KnowledgeFile
    from open_webui.models.users import Users
    from open_webui.utils.access_control.files import has_access_to_file

    seeded.run(seed_resource, seeded, 'file')

    async def verify():
        async with seeded.sessions() as db:
            user = await Users.get_user_by_id(principal, db=db)
            assert await has_access_to_file('target', permission, user, db=db)
            await db.execute(delete(KnowledgeFile).where(KnowledgeFile.file_id == 'target'))
            await db.commit()
            assert not await has_access_to_file('target', permission, user, db=db)

    seeded.run(verify)
