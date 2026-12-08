"""The thread object download relays soev-api's answer for the signed-in user and keeps nothing of its own."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from open_webui.soev import thread_objects
from open_webui.soev.client import SoevApiError
from open_webui.soev.thread_routes import create_thread_router
from open_webui.utils.auth import get_verified_user

THREAD = 'fictional-thread'
OBJECT = 'a' * 32
ROUTE = f'/api/v1/threads/{THREAD}/objects/{OBJECT}'


class FakeClient:
    def __init__(self, *, error: SoevApiError | None = None):
        self.error, self.calls, self.closed = error, [], False

    @asynccontextmanager
    async def stream_response(self, path, *, as_user):
        self.calls.append((path, as_user))
        if self.error is not None:
            raise self.error

        async def body():
            yield b'fictional '
            yield b'bytes'

        response = SimpleNamespace(
            headers=httpx.Headers(
                {
                    'content-type': 'application/pdf',
                    'content-length': '15',
                    'content-disposition': "attachment; filename*=UTF-8''Fictional%20report.pdf",
                    'x-soev-content-sha256': 'f' * 64,
                    'x-soev-object-namespace': 'sandbox_files',
                    'set-cookie': 'leak=1',
                }
            ),
            aiter_bytes=body,
        )
        try:
            yield response
        finally:
            self.closed = True


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    router = create_thread_router(AsyncMock(return_value=[]))
    router.routes = [route for route in router.routes if route.path == '/{thread_id}/objects/{object_id}']
    app.include_router(router, prefix='/api/v1/threads')
    app.dependency_overrides[get_verified_user] = lambda: SimpleNamespace(id='fictional-fern', role='user')
    client = FakeClient()
    monkeypatch.setattr(thread_objects, 'v2_enabled', lambda: True)
    monkeypatch.setattr(thread_objects.identity, 'build_client', lambda: client)
    return SimpleNamespace(app=app, client=client, monkeypatch=monkeypatch)


async def _get(app, url, **kwargs):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://owui.test') as browser:
        return await browser.get(url, **kwargs)


@pytest.mark.asyncio
async def test_owner_download_relays_the_bytes_as_the_signed_in_user(api):
    response = await _get(api.app, ROUTE, params={'name': 'Fictional report.pdf'})
    assert response.status_code == 200
    assert response.content == b'fictional bytes'
    assert api.client.calls == [
        (f'/v1/chat/threads/{THREAD}/objects/{OBJECT}?name=Fictional%20report.pdf', 'owui:user:fictional-fern')
    ]
    assert response.headers['content-type'] == 'application/pdf'
    assert response.headers['content-disposition'] == "attachment; filename*=UTF-8''Fictional%20report.pdf"
    assert response.headers['x-soev-content-sha256'] == 'f' * 64
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['content-security-policy'] == "sandbox; default-src 'none'"
    assert 'no-store' in response.headers['cache-control']
    assert 'set-cookie' not in response.headers
    assert api.client.closed


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [403, 404])
async def test_another_persons_or_unknown_object_reads_as_missing(api, status):
    api.client.error = SoevApiError(status, 'not_found', 'Not found')
    response = await _get(api.app, ROUTE)
    assert response.status_code == 404
    assert response.json() == {'state': 'unavailable'}
    assert 'Not found' not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'url',
    [
        f'/api/v1/threads/{THREAD}/objects/{"A" * 32}',
        f'/api/v1/threads/{THREAD}/objects/{OBJECT[:-1]}',
        f'/api/v1/threads/fictional%20thread/objects/{OBJECT}',
        f'{ROUTE}?name=',
        f'{ROUTE}?name=..%2Fescape',
        f'{ROUTE}?name=back%5Cslash',
        f'{ROUTE}?name=line%0Abreak',
    ],
)
async def test_malformed_ids_and_names_never_reach_the_platform(api, url):
    response = await _get(api.app, url)
    assert response.status_code == 422
    assert api.client.calls == []


@pytest.mark.asyncio
async def test_without_the_agent_route_there_is_nothing_to_download(api):
    api.monkeypatch.setattr(thread_objects, 'v2_enabled', lambda: False)
    response = await _get(api.app, ROUTE)
    assert response.status_code == 404
    assert api.client.calls == []
