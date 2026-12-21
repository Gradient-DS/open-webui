"""Terminal proxy paths never reach the orchestrator administrator API."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from open_webui.routers import terminals
from starlette.requests import Request


@pytest.fixture
def proxy(monkeypatch):
    connection = {'id': 'server', 'url': 'https://terminal.example/root', 'key': 'admin-key'}
    monkeypatch.setattr(terminals.Config, 'get', AsyncMock(return_value=[connection]))
    monkeypatch.setattr(terminals.Groups, 'get_groups_by_member_id', AsyncMock(return_value=[]))
    monkeypatch.setattr(terminals, 'has_connection_access', AsyncMock(return_value=True))
    response = SimpleNamespace(headers={}, read=AsyncMock(return_value=b'ok'), release=AsyncMock(), status=200)
    session = SimpleNamespace(request=AsyncMock(return_value=response), close=AsyncMock())
    monkeypatch.setattr(terminals.aiohttp, 'ClientSession', Mock(return_value=session))
    request = Request({'type': 'http', 'method': 'GET', 'path': '/', 'query_string': b'', 'headers': []})
    request._body = b''
    return SimpleNamespace(connection=connection, session=session, request=request, user=SimpleNamespace(id='user'))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'path',
    [
        'api/v1/policies',
        'api/v1/policies/evil',
        'api/v1/status',
        'api/v1/terminals',
        'api/v1/terminals/stop',
        'api/v1/%70olicies',
        'api/v1/%2570olicies',
        'api/v1/policies/../status',
    ],
)
async def test_admin_paths_are_refused_before_sending_shared_key(proxy, path):
    result = await terminals.proxy_terminal('server', path, proxy.request, proxy.user)
    assert result.status_code == 403
    proxy.session.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_user_api_still_works_without_following_redirects(proxy):
    result = await terminals.proxy_terminal('server', 'api/terminals/session', proxy.request, proxy.user)
    assert result.status_code == 200
    assert proxy.session.request.await_args.kwargs['allow_redirects'] is False


@pytest.mark.parametrize('path', ['a/.\t./api/v1/status', 'api/v1/sta\ntus', 'api/v1/sta\rtus'])
def test_url_control_characters_cannot_change_the_checked_path(path):
    assert terminals._sanitize_proxy_path(path) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'path',
    [
        'p/other-policy/execute',
        'p/other-policy',
        'p',
        '/p/other-policy/execute',
        '%70/other-policy/execute',
        'x/../p/other-policy/execute',
    ],
)
async def test_a_connection_without_a_policy_cannot_be_pointed_at_one(proxy, path):
    result = await terminals.proxy_terminal('server', path, proxy.request, proxy.user)
    assert result.status_code == 403
    proxy.session.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_pinned_connection_reaches_only_its_own_policy(proxy):
    proxy.connection['policy_id'] = 'own-policy'
    result = await terminals.proxy_terminal('server', 'execute', proxy.request, proxy.user)
    assert result.status_code == 200
    assert proxy.session.request.await_args.kwargs['url'] == 'https://terminal.example/root/p/own-policy/execute'

    # A policy segment after the pinned prefix is a path inside the own policy, which the orchestrator does not route.
    await terminals.proxy_terminal('server', 'p/other-policy/execute', proxy.request, proxy.user)
    sent = proxy.session.request.await_args.kwargs['url']
    assert sent.startswith('https://terminal.example/root/p/own-policy/')


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['proxy/8080/index.html', 'ports', 'files/read', 'execute'])
async def test_ordinary_terminal_paths_still_pass_without_a_policy(proxy, path):
    result = await terminals.proxy_terminal('server', path, proxy.request, proxy.user)
    assert result.status_code == 200
