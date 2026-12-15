"""Remote chat images are read with a size cap and never content-decoded (GHSA-w8j8-jv6j-3m47)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest
from multidict import CIMultiDict
from open_webui.models.config import Config
from open_webui.utils import files

MB = 1024 * 1024


class FakeContent:
    def __init__(self, body: bytes):
        self._body = body
        self.chunks_read = 0

    async def iter_chunked(self, size):
        for start in range(0, len(self._body), size):
            self.chunks_read += 1
            yield self._body[start : start + size]


class FakeResponse:
    def __init__(self, body: bytes, headers: dict):
        self.headers = CIMultiDict(headers)
        self.content = FakeContent(body)

    def raise_for_status(self):
        pass


@pytest.fixture
def serve(monkeypatch):
    state = {'max_size': None, 'request_headers': None}

    async def config_get(key, default=None):
        assert key == 'rag.file.max_size'
        return state['max_size']

    monkeypatch.setattr(Config, 'get', config_get)
    monkeypatch.setattr(files, 'validate_url', lambda url: True)

    def install(body: bytes, headers: dict) -> FakeResponse:
        response = FakeResponse(body, headers)

        class Session:
            @asynccontextmanager
            async def get(self, url, **kwargs):
                state['request_headers'] = kwargs.get('headers')
                state['auto_decompress'] = kwargs.get('auto_decompress', True)
                yield response

        @asynccontextmanager
        async def session():
            yield Session()

        monkeypatch.setattr(files, 'get_ssrf_safe_session', session)
        return response

    state['install'] = install
    return state


def _fetch():
    return asyncio.run(files.get_image_base64_from_url('https://images.example.test/cat.png'))


def test_small_image_is_inlined_and_identity_is_requested(serve):
    serve['install'](b'\x89PNG', {'Content-Type': 'image/png'})

    assert _fetch() == 'data:image/png;base64,iVBORw=='
    assert serve['request_headers'] == {'Accept-Encoding': 'identity'}
    assert serve['auto_decompress'] is False


def test_content_encoded_response_is_skipped(serve):
    response = serve['install'](b'x' * 10, {'Content-Type': 'image/png', 'Content-Encoding': 'gzip'})

    assert _fetch() is None
    assert response.content.chunks_read == 0


def test_body_over_the_file_size_cap_is_dropped_while_streaming(serve):
    serve['max_size'] = 1
    response = serve['install'](b'x' * (2 * MB), {'Content-Type': 'image/png'})

    assert _fetch() is None
    assert response.content.chunks_read == MB // (64 * 1024) + 1
