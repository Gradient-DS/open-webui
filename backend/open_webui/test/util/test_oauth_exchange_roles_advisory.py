"""OAuth exchange must enforce role policy when userinfo omits roles."""

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi import HTTPException
from open_webui.utils import oauth


@pytest.fixture
def manager(monkeypatch):
    runtime = SimpleNamespace(
        ENABLE_OAUTH_ROLE_MANAGEMENT=True,
        OAUTH_ROLES_CLAIM='roles',
        OAUTH_ALLOWED_ROLES=['user'],
        OAUTH_ADMIN_ROLES=['admin'],
        DEFAULT_USER_ROLE='pending',
    )
    monkeypatch.setattr(oauth, 'get_oauth_runtime_config', AsyncMock(return_value=runtime))
    monkeypatch.setattr(oauth.Users, 'get_num_users', AsyncMock(return_value=2))
    return oauth.OAuthManager.__new__(oauth.OAuthManager)


async def exchange_role(manager, user, user_data, token):
    # Mirror the exchange caller before and after the role-token argument was added.
    kwargs = {'access_token': token} if 'access_token' in inspect.signature(manager.get_user_role).parameters else {}
    return await manager.get_user_role(user, user_data, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize('claims', [{}, {'roles': []}, {'roles': ['revoked']}])
async def test_exchange_cannot_keep_prior_role_without_allowed_claim(manager, claims):
    token = jwt.encode(claims, 'test', algorithm='HS256')
    with pytest.raises(HTTPException) as error:
        await exchange_role(manager, SimpleNamespace(role='admin'), {}, token)
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_exchange_can_read_provider_validated_access_token_roles(manager):
    token = jwt.encode({'roles': ['user']}, 'test', algorithm='HS256')
    assert await exchange_role(manager, SimpleNamespace(role='admin'), {}, token) == 'user'


@pytest.mark.asyncio
async def test_empty_userinfo_roles_do_not_fall_back_to_privileged_token_roles(manager):
    token = jwt.encode({'roles': ['admin']}, 'test', algorithm='HS256')
    with pytest.raises(HTTPException):
        await exchange_role(manager, SimpleNamespace(role='user'), {'roles': []}, token)


@pytest.mark.asyncio
async def test_browser_login_retains_documented_missing_claim_behavior(manager):
    assert await manager.get_user_role(SimpleNamespace(role='user'), {}) == 'user'


def test_exchange_route_passes_its_validated_provider_token_to_role_policy():
    path = Path(__file__).resolve().parents[2] / 'routers/auths.py'
    tree = ast.parse(path.read_text())
    route = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'token_exchange')
    call = next(
        node
        for node in ast.walk(route)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'update_user_role_from_oauth'
    )
    token = next((kw.value for kw in call.keywords if kw.arg == 'access_token'), None)
    assert isinstance(token, ast.Attribute) and token.attr == 'token'
    assert isinstance(token.value, ast.Name) and token.value.id == 'form_data'
