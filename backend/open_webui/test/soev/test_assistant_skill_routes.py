"""The skill-folder routes relay to the platform: the owner writes, whoever may use the assistant reads."""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from open_webui.internal.db import get_async_session
from open_webui.models.models import ModelMeta, ModelModel, ModelParams
from open_webui.routers import assistant_skill_files as routes
from open_webui.soev.client import SoevApiError
from open_webui.utils.auth import get_verified_user

PATH = '/models/id/fable%2Fhelper'


def saved_model(**update) -> ModelModel:
    fields = {
        'id': 'fable/helper',
        'user_id': 'fern',
        'name': 'Fable helper',
        'base_model_id': 'llm',
        'meta': ModelMeta(capabilities={'workspace': True}),
        'params': ModelParams(),
        'is_active': True,
        'created_at': 1,
        'updated_at': 1,
    }
    return ModelModel(**(fields | update))


@pytest.fixture
def api(monkeypatch):
    from open_webui import config

    state = SimpleNamespace(user=SimpleNamespace(id='fern', role='user'), model=saved_model(), readers={'lark'})
    monkeypatch.setattr(config, 'SOEV_API_URL', 'https://soev.invalid')
    monkeypatch.setattr(routes.Models, 'get_model_by_id', AsyncMock(side_effect=lambda *a, **k: state.model))

    async def has_access(*, user_id, resource_type, resource_id, permission, db=None):
        assert (resource_type, resource_id, permission) == ('model', 'fable/helper', 'read')
        return user_id in state.readers

    monkeypatch.setattr(routes.AccessGrants, 'has_access', has_access)
    state.skills = SimpleNamespace(
        files=AsyncMock(return_value=[{'path': 'scripts/run.py', 'size': 9}]),
        put_file=AsyncMock(return_value='stored'),
        delete_file=AsyncMock(),
        bundle=AsyncMock(return_value=b'PK fictional zip'),
    )
    for name in ('files', 'put_file', 'delete_file', 'bundle'):
        monkeypatch.setattr(routes.assistant_skills, name, getattr(state.skills, name))
    app = FastAPI()

    @app.exception_handler(SoevApiError)
    async def refusal(request, error):
        return JSONResponse(status_code=error.status, content={'detail': 'Refused'})

    app.include_router(routes.router, prefix='/models')
    app.dependency_overrides[get_verified_user] = lambda: state.user
    app.dependency_overrides[get_async_session] = lambda: None
    state.client = TestClient(app, raise_server_exceptions=False)
    return state


def put(api, path='scripts/run.py', body=b'print(1)\n', language='en-US'):
    return api.client.put(
        f'{PATH}/skill-files',
        data={'path': path},
        files={'file': ('run.py', body, 'text/x-python')},
        headers={'Accept-Language': language},
    )


def test_the_owner_stores_a_file_by_its_path_with_its_digest(api):
    response = put(api)
    assert response.status_code == 200, response.text
    assert response.json() == {'path': 'scripts/run.py', 'size': 9, 'status': 'stored'}
    call = api.skills.put_file.await_args
    assert call.args[1] == 'scripts/run.py'
    assert call.kwargs['size'] == 9 and call.kwargs['content_type'] == 'text/x-python'
    assert call.kwargs['sha256'] == hashlib.sha256(b'print(1)\n').hexdigest()


@pytest.mark.parametrize('user', ['lark', 'dana'])
def test_only_the_owner_writes_the_folder(api, user):
    api.user.id = user
    assert put(api).status_code == 403
    assert api.client.delete(f'{PATH}/skill-files', params={'path': 'scripts/run.py'}).status_code == 403
    api.skills.put_file.assert_not_awaited()
    api.skills.delete_file.assert_not_awaited()


def test_a_reader_lists_and_exports_and_a_stranger_is_refused(api):
    api.user.id = 'lark'
    assert api.client.get(f'{PATH}/skill-files').json() == [{'path': 'scripts/run.py', 'size': 9}]
    export = api.client.get(f'{PATH}/skill')
    assert export.status_code == 200 and export.content == b'PK fictional zip'
    assert export.headers['content-disposition'] == 'attachment; filename="fable-helper.skill"'
    api.user.id = 'dana'
    assert api.client.get(f'{PATH}/skill-files').status_code == 403
    assert api.client.get(f'{PATH}/skill').status_code == 403
    assert api.skills.files.await_count == 1 and api.skills.bundle.await_count == 1


def test_a_model_that_is_no_assistant_has_no_folder(api):
    api.model = saved_model(base_model_id=None)
    assert api.client.get(f'{PATH}/skill-files').status_code == 404
    assert put(api).status_code == 404


@pytest.mark.parametrize('path', ['SKILL.md', 'soev.json', '../escape.py', 'a//b', 'a\\b'])
def test_a_path_outside_the_folder_or_reserved_is_refused_in_the_callers_language(api, path):
    response = put(api, path=path, language='nl-NL')
    assert response.status_code == 400
    assert response.json()['detail'].startswith('Gebruik een relatief pad')
    assert api.client.delete(f'{PATH}/skill-files', params={'path': path}).status_code == 400
    api.skills.put_file.assert_not_awaited()


def test_an_empty_or_oversized_file_is_refused_before_the_platform(api, monkeypatch):
    assert put(api, body=b'').status_code == 400
    monkeypatch.setattr(routes, 'MAX_COMPRESSED', 4)
    assert put(api, body=b'12345').status_code == 413
    api.skills.put_file.assert_not_awaited()


def test_a_folder_limit_the_platform_module_reports_is_a_refusal(api):
    api.skills.put_file.side_effect = ValueError('count')
    response = put(api)
    assert response.status_code == 400 and 'at most 498 files' in response.json()['detail']


def test_without_the_platform_the_folder_is_unavailable(api, monkeypatch):
    from open_webui import config

    monkeypatch.setattr(config, 'SOEV_API_URL', '')
    assert api.client.get(f'{PATH}/skill-files').status_code == 503
