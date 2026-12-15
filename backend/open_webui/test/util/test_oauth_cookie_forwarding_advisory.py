"""OAuth credentials do not implicitly forward the browser's session cookies."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.routers import openai
from open_webui.utils import tools
from test_terminal_admin_proxy_advisory import proxy as proxy


@pytest.fixture
def request_with_cookies():
    manager = SimpleNamespace(get_oauth_token=AsyncMock(return_value={'access_token': 'provider-token'}))
    return SimpleNamespace(
        cookies={'token': 'webui-session', 'oauth_session_id': 'oauth-session'},
        state=SimpleNamespace(token=SimpleNamespace(credentials='webui-session')),
        app=SimpleNamespace(state=SimpleNamespace(oauth_manager=manager)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('forward', [None, False, True])
async def test_openai_oauth_sends_provider_token_and_only_opted_in_cookies(request_with_cookies, forward):
    config = {'auth_type': 'system_oauth'}
    if forward is not None:
        config['forward_cookies'] = forward
    headers, cookies = await openai.get_headers_and_cookies(
        request_with_cookies, 'https://provider.example', config=config, user=SimpleNamespace(id='user')
    )
    assert headers['Authorization'] == 'Bearer provider-token'
    assert cookies == (request_with_cookies.cookies if forward else {})


@pytest.mark.asyncio
@pytest.mark.parametrize('forward', [None, False, True])
async def test_tool_oauth_cookies_require_explicit_setting(request_with_cookies, forward):
    connection = {'auth_type': 'system_oauth'}
    if forward is not None:
        connection['forward_cookies'] = forward
    headers, cookies = await tools.build_tool_server_headers(
        connection=connection,
        request=request_with_cookies,
        user=SimpleNamespace(id='user'),
        server_id='server',
        extra_params={'__oauth_token__': {'access_token': 'provider-token'}},
    )
    assert headers['Authorization'] == 'Bearer provider-token'
    assert cookies == (request_with_cookies.cookies if forward else {})


@pytest.mark.asyncio
@pytest.mark.parametrize('forward', [None, False, True])
async def test_terminal_proxy_oauth_cookies_require_explicit_setting(proxy, forward):
    from open_webui.routers import terminals

    proxy.connection['auth_type'] = 'system_oauth'
    if forward is not None:
        proxy.connection['forward_cookies'] = forward
    proxy.request._cookies = {'token': 'webui-session', 'oauth_session_id': 'oauth-session'}
    manager = SimpleNamespace(get_oauth_token=AsyncMock(return_value={'access_token': 'provider-token'}))
    proxy.request.scope['app'] = SimpleNamespace(state=SimpleNamespace(oauth_manager=manager))
    result = await terminals.proxy_terminal('server', 'openapi.json', proxy.request, proxy.user)
    assert result.status_code == 200
    sent = proxy.session.request.await_args.kwargs
    assert sent['headers']['Authorization'] == 'Bearer provider-token'
    assert sent['cookies'] == (proxy.request.cookies if forward else {})


@pytest.mark.asyncio
async def test_terminal_tool_setup_does_not_send_webui_cookies(monkeypatch, request_with_cookies):
    connection = {'id': 'server', 'url': 'https://terminal.example', 'auth_type': 'system_oauth'}
    monkeypatch.setattr(tools.Config, 'get', AsyncMock(return_value=[connection]))
    monkeypatch.setattr(tools.Groups, 'get_groups_by_member_id', AsyncMock(return_value=[]))
    monkeypatch.setattr(tools, 'has_connection_access', AsyncMock(return_value=True))
    monkeypatch.setattr(
        tools,
        'get_terminal_servers',
        AsyncMock(
            return_value=[
                {'id': 'server', 'url': connection['url'], 'specs': [{'name': 'run_command', 'parameters': {}}]}
            ]
        ),
    )
    cwd, prompt = AsyncMock(return_value=''), AsyncMock(return_value='')
    monkeypatch.setattr(tools, 'get_terminal_cwd', cwd)
    monkeypatch.setattr(tools, 'get_terminal_system_prompt', prompt)
    await tools.get_terminal_tools(
        request_with_cookies,
        'server',
        SimpleNamespace(id='user'),
        {'__oauth_token__': {'access_token': 'provider-token'}},
    )
    assert cwd.await_args.args[2] == {}
    assert prompt.await_args.args[2] == {}
