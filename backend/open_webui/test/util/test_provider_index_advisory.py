"""Explicit connection indexes are administrator-only, including query parameters."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from open_webui.routers import ollama, openai
from open_webui.utils import auth


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'module,path', [(ollama, '/api/tags'), (ollama, '/api/version'), (ollama, '/v1/models'), (openai, '/models')]
)
@pytest.mark.parametrize('suffix', ['?url_idx=0', '/0'])
async def test_non_admin_cannot_select_backend(module, path, suffix, monkeypatch):
    user = SimpleNamespace(id='user', role='user')
    configured = AsyncMock(return_value=False)
    monkeypatch.setattr(module.Config, 'get', configured)
    app = FastAPI()
    app.include_router(module.router)
    app.dependency_overrides[auth.get_verified_user] = lambda: user
    app.dependency_overrides[auth.get_current_user] = lambda: user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url='http://test'
    ) as client:
        response = await client.get(path + suffix)
    assert response.status_code == 401, response.text
    configured.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_acl_bypass_does_not_allow_a_disabled_inference_backend(monkeypatch):
    monkeypatch.setattr(ollama, 'BYPASS_MODEL_ACCESS_CONTROL', True)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(OLLAMA_MODELS={'model': {'urls': [0]}})))
    with pytest.raises(HTTPException) as error:
        await ollama.validate_ollama_backend_idx(request, 'model', 1, SimpleNamespace(role='user'))
    assert error.value.status_code == 403
    await ollama.validate_ollama_backend_idx(request, 'model', 0, SimpleNamespace(role='user'))
