"""Remote fetches ask for an uncompressed body and refuse one that arrives compressed anyway."""

import gzip
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from open_webui.constants import ERROR_MESSAGES
from open_webui.retrieval.web import utils as web
from open_webui.routers import retrieval
from open_webui.utils import webhook

EXPANDED_BYTES = 20 * 1024 * 1024
COMPRESSED_PAGE = gzip.compress(b'<html><body>' + b' ' * EXPANDED_BYTES + b'</body></html>')
PLAIN_PAGE = b'<html><head><title>Plain</title></head><body>plain content</body></html>'


class _Handler(BaseHTTPRequestHandler):
    """Answers /compressed with a gzip body whatever the client asked for."""

    def _answer(self):
        self.server.accept_encodings.append(self.headers.get('Accept-Encoding'))
        if self.command == 'POST':
            self.rfile.read(int(self.headers.get('Content-Length') or 0))
        compressed = self.path.startswith('/compressed')
        body = COMPRESSED_PAGE if compressed else PLAIN_PAGE
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        if compressed:
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
            self.server.bodies_sent += 1
        except OSError:
            pass

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    for module in (web, retrieval, webhook):
        monkeypatch.setattr(module, 'validate_url', lambda url: True, raising=False)
    monkeypatch.setattr(web, 'ENABLE_LOCAL_WEB_FETCH', True)
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.delenv(name, raising=False)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    httpd.accept_encodings = []
    httpd.bodies_sent = 0
    httpd.url = f'http://127.0.0.1:{httpd.server_address[1]}'
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def _loader(url: str) -> web.SafeWebBaseLoader:
    return web.SafeWebBaseLoader(web_paths=[url], requests_per_second=2, continue_on_failure=True)


def _is_refusal(error: Exception) -> bool:
    return str(ERROR_MESSAGES.COMPRESSED_RESPONSE.value) in str(error)


@pytest.mark.asyncio
async def test_url_document_fetch_refuses_a_compressed_body(server):
    with pytest.raises(ValueError) as refused:
        await retrieval._fetch_url(f'{server.url}/compressed', None)
    assert _is_refusal(refused.value)
    assert server.accept_encodings == ['identity']

    assert await retrieval._fetch_url(f'{server.url}/plain', None) == {'kind': 'web'}


@pytest.mark.asyncio
async def test_web_page_loader_refuses_a_compressed_body_on_both_paths(server):
    with pytest.raises(ValueError) as refused:
        await _loader(f'{server.url}/compressed')._fetch(f'{server.url}/compressed')
    assert _is_refusal(refused.value)

    with pytest.raises(ValueError) as refused:
        _loader(f'{server.url}/compressed')._scrape(f'{server.url}/compressed')
    assert _is_refusal(refused.value)
    assert _loader(f'{server.url}/compressed').load() == []
    assert set(server.accept_encodings) == {'identity'}


@pytest.mark.asyncio
async def test_web_page_loader_still_reads_an_uncompressed_page(server):
    documents = _loader(f'{server.url}/plain').load()
    assert [document.page_content for document in documents] == ['Plainplain content']
    documents = await _loader(f'{server.url}/plain').aload()
    assert [document.page_content for document in documents] == ['Plainplain content']


@pytest.mark.parametrize('asynchronous', [False, True], ids=['sync', 'async'])
@pytest.mark.asyncio
async def test_browser_loader_aborts_a_navigation_answered_compressed(server, asynchronous):
    loader = web.SafePlaywrightURLLoader(web_paths=[server.url], verify_ssl=False, trust_env=False)
    for path, refused in (('/compressed', True), ('/plain', False)):
        route = MagicMock()
        route.request.url = f'{server.url}{path}'
        route.request.method = 'GET'
        route.request.post_data_buffer = None
        if asynchronous:
            route.request.all_headers = AsyncMock(return_value={'accept-encoding': 'gzip, br'})
            route.abort = AsyncMock()
            route.fulfill = AsyncMock()
            async with web.get_ssrf_safe_session(trust_env=False) as session:
                await loader._intercept_navigation(route, session)
        else:
            route.request.all_headers.return_value = {'accept-encoding': 'gzip, br'}
            with web.get_ssrf_safe_requests_session(trust_env=False) as session:
                loader._intercept_navigation_sync(route, session)
        assert route.abort.called is refused
        assert route.fulfill.called is not refused
    assert set(server.accept_encodings) == {'identity'}


@pytest.mark.asyncio
async def test_webhook_delivery_leaves_a_compressed_reply_unread(server, monkeypatch):
    read = []
    original = aiohttp.ClientResponse.text

    async def text(self, *args, **kwargs):
        read.append(str(self.url))
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(aiohttp.ClientResponse, 'text', text)
    assert await webhook.post_webhook('app', f'{server.url}/compressed', 'message', {'action': 'test'}) is True
    assert read == []
    assert await webhook.post_webhook('app', f'{server.url}/plain', 'message', {'action': 'test'}) is True
    assert read == [f'{server.url}/plain']
    assert set(server.accept_encodings) == {'identity'}


def test_guarded_sessions_that_accept_compression_keep_working(server):
    # Outbound calls to document services share the adapter and do not ask for identity.
    with web.get_ssrf_safe_requests_session(trust_env=False) as session:
        response = session.get(f'{server.url}/compressed', stream=True)
        assert response.headers['Content-Encoding'] == 'gzip'
        response.close()
