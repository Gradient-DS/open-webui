"""An open raw terminal WebSocket must observe access revocation."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.routers import terminals


@pytest.mark.asyncio
async def test_open_socket_rechecks_access_and_cancels_both_relays(monkeypatch):
    user = SimpleNamespace(id='user')
    connection = {'id': 'server', 'url': 'https://terminal.example', 'key': 'key'}
    monkeypatch.setattr(
        terminals, '_resolve_authenticated_connection', AsyncMock(return_value=(user, connection, '', 'jwt'))
    )
    recheck = AsyncMock(return_value=None)
    monkeypatch.setattr(terminals, '_resolve_terminal_access', recheck, raising=False)
    monkeypatch.setattr(terminals, 'publish_event', AsyncMock())
    real_sleep = asyncio.sleep

    async def tick(seconds):
        assert seconds == 10
        await real_sleep(0)

    monkeypatch.setattr(terminals.asyncio if hasattr(terminals, 'asyncio') else asyncio, 'sleep', tick)
    waiting = asyncio.Event()
    cancelled = []

    async def receive():
        try:
            await waiting.wait()
        finally:
            cancelled.append('client')

    class Upstream:
        send_str = AsyncMock()

        async def __aiter__(self):
            try:
                await waiting.wait()
                yield None
            finally:
                cancelled.append('upstream')

    @asynccontextmanager
    async def connect(*args, **kwargs):
        yield Upstream()

    session = SimpleNamespace(ws_connect=connect, close=AsyncMock())
    monkeypatch.setattr(terminals.aiohttp, 'ClientSession', lambda: session)
    ws = SimpleNamespace(accept=AsyncMock(), close=AsyncMock(), receive=receive, scope={})
    await asyncio.wait_for(terminals.ws_terminal(ws, 'server', 'session'), timeout=0.5)
    recheck.assert_awaited_once_with(ws, 'server', 'jwt')
    assert sorted(cancelled) == ['client', 'upstream']
    session.close.assert_awaited_once()
    ws.close.assert_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('revoked', ['token', 'removed', 'disabled', 'grant'])
async def test_access_recheck_closes_revoked_sessions(monkeypatch, revoked):
    connection = {'id': 'server', 'url': 'https://terminal.example', 'enabled': revoked != 'disabled'}
    monkeypatch.setattr(
        terminals,
        'get_verified_user_by_token',
        AsyncMock(return_value=None if revoked == 'token' else SimpleNamespace(id='user')),
    )
    monkeypatch.setattr(terminals.Config, 'get', AsyncMock(return_value=[] if revoked == 'removed' else [connection]))
    monkeypatch.setattr(terminals, 'has_connection_access', AsyncMock(return_value=revoked != 'grant'))
    ws = SimpleNamespace(close=AsyncMock(), app=SimpleNamespace(state=SimpleNamespace(redis=None)))
    assert await terminals._resolve_terminal_access(ws, 'server', 'jwt') is None
    ws.close.assert_awaited_once()
