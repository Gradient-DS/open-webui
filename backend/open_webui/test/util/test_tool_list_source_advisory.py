"""Tool listings carry no tool source (GHSA-3r7g-q6cg-q2vx)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from open_webui.internal import db as database
from open_webui.internal.db import Base
from open_webui.models.tools import Tool, Tools
from open_webui.routers import tools as tools_router

SOURCE = 'class Tools:\n    marker = "source-marker"\n'


@pytest_asyncio.fixture
async def db(monkeypatch):
    # Model methods then run on the session a caller passes, as with session sharing in production.
    monkeypatch.setattr(database, 'DATABASE_ENABLE_SESSION_SHARING', True)
    engine = create_async_engine(
        'sqlite+aiosqlite:///:memory:', connect_args={'check_same_thread': False}, poolclass=StaticPool
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(
            Tool(
                id='shared_tool',
                user_id='owner',
                name='Shared tool',
                content=SOURCE,
                specs=[{'name': 'run'}],
                meta={'description': 'A tool shared for reading'},
                updated_at=1,
                created_at=1,
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_deferred_listing_does_not_load_the_source(db):
    (listed,) = await Tools.get_tools(defer_content=True, db=db)
    assert listed.content is None
    assert listed.specs == [{'name': 'run'}]

    (full,) = await Tools.get_tools(db=db)
    assert full.content == SOURCE


@pytest.mark.asyncio
async def test_list_routes_answer_without_the_source(db, monkeypatch):
    async def no_servers(request):
        return []

    async def config_get(key, default=None):
        return default

    monkeypatch.setattr(tools_router, 'get_tool_servers', no_servers)
    monkeypatch.setattr(tools_router.Config, 'get', config_get)
    monkeypatch.setattr(tools_router, 'BYPASS_ADMIN_ACCESS_CONTROL', True)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(TOOLS={})))
    admin = SimpleNamespace(id='admin', role='admin')

    listed = await tools_router.get_tools(request, user=admin, db=db)
    assert [tool.id for tool in listed] == ['shared_tool']
    assert 'source-marker' not in listed[0].model_dump_json()

    listed = await tools_router.get_tool_list(user=admin, db=db)
    assert [tool.id for tool in listed] == ['shared_tool']
    assert 'source-marker' not in listed[0].model_dump_json()
