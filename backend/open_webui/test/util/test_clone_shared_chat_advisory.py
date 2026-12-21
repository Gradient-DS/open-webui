"""A share withdrawn while it is being copied is refused (GHSA-h8qr-3g95-54jv)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from open_webui.models.access_grants import AccessGrants
from open_webui.models.chats import Chat
from open_webui.models.shared_chats import SharedChat, SharedChats, SharedChatsTable
from open_webui.routers import chats as chats_router

CONTENT = {'history': {'currentId': 'a1', 'messages': {'a1': {'id': 'a1', 'role': 'assistant', 'content': 'x'}}}}


@pytest.mark.parametrize('caller', ('outsider', 'reader'))
@pytest.mark.asyncio
async def test_a_share_withdrawn_during_the_copy_is_refused(memory_db, monkeypatch, caller):
    """The share is there for the route's first lookup and gone for every later one."""
    memory_db.add(Chat(id='chat', user_id='owner', title='original', chat=CONTENT, created_at=1, updated_at=1))
    memory_db.add(
        SharedChat(
            id='share', chat_id='chat', user_id='owner', title='original', chat=CONTENT, created_at=1, updated_at=1
        )
    )
    await memory_db.commit()
    await AccessGrants.set_access_grants(
        'shared_chat', 'chat', [{'principal_type': 'user', 'principal_id': 'reader', 'permission': 'read'}]
    )

    lookups = []
    found = SharedChatsTable.get_by_id

    async def withdrawn_after_the_first_lookup(self, share_id, db=None):
        lookups.append(share_id)
        return await found(self, share_id, db=db) if len(lookups) == 1 else None

    async def permitted(request, user, db):
        return None

    monkeypatch.setattr(type(SharedChats), 'get_by_id', withdrawn_after_the_first_lookup)
    monkeypatch.setattr(chats_router, 'require_chat_import_permission', permitted)

    with pytest.raises(HTTPException) as refused:
        await chats_router.clone_shared_chat_by_id(
            None, 'share', user=SimpleNamespace(id=caller, role='user'), db=memory_db
        )

    assert refused.value.status_code == 401
    assert lookups
    assert list(await memory_db.scalars(select(Chat.id).where(Chat.user_id == caller))) == []
