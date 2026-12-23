import base64
from unittest.mock import MagicMock

import pytest
from open_webui.services.email import graph_mail_client


class _Resp:
    status_code = 202
    headers: dict = {}

    def raise_for_status(self):
        return None


class _FakeClient:
    last_json: dict = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeClient.last_json = json
        return _Resp()


def _patch_from_address(monkeypatch):
    """send_mail reads ``await Config.get('email.from_address')`` (the storage
    key of EMAIL_FROM_ADDRESS); patch the per-key read so no config DB is hit."""

    async def fake_get(key, default=None):
        return {'email.from_address': 'no-reply@soev.ai'}.get(key, default)

    monkeypatch.setattr(graph_mail_client.Config, 'get', staticmethod(fake_get))


def _app():
    return MagicMock()


async def _fake_token(app):
    return 'tok'


@pytest.mark.asyncio
async def test_send_mail_includes_attachments(monkeypatch):
    monkeypatch.setattr(graph_mail_client, 'get_mail_access_token', _fake_token)
    monkeypatch.setattr(graph_mail_client.httpx, 'AsyncClient', _FakeClient)
    _patch_from_address(monkeypatch)

    attachments = [
        {
            '@odata.type': '#microsoft.graph.fileAttachment',
            'name': 'x.md',
            'contentType': 'text/markdown',
            'contentBytes': base64.b64encode(b'hi').decode('ascii'),
        }
    ]
    ok = await graph_mail_client.send_mail(_app(), 'to@x.nl', 'subj', '<p>body</p>', attachments=attachments)
    assert ok is True
    assert _FakeClient.last_json['message']['attachments'] == attachments


@pytest.mark.asyncio
async def test_send_mail_without_attachments_has_no_key(monkeypatch):
    monkeypatch.setattr(graph_mail_client, 'get_mail_access_token', _fake_token)
    monkeypatch.setattr(graph_mail_client.httpx, 'AsyncClient', _FakeClient)
    _patch_from_address(monkeypatch)

    await graph_mail_client.send_mail(_app(), 'to@x.nl', 'subj', '<p>body</p>')
    assert 'attachments' not in _FakeClient.last_json['message']


@pytest.mark.asyncio
@pytest.mark.parametrize('deployment, sender', [('mail@x.nl', 'mail@x.nl'), ('', None)])
async def test_empty_stored_sender_uses_the_deployment_or_refuses(monkeypatch, deployment, sender):
    urls = []

    class Client(_FakeClient):
        async def post(self, url, headers=None, json=None):
            urls.append(url)
            return _Resp()

    async def empty(key, default=None):
        return ''

    monkeypatch.setattr(graph_mail_client, 'get_mail_access_token', _fake_token)
    monkeypatch.setattr(graph_mail_client.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(graph_mail_client.Config, 'get', staticmethod(empty))
    monkeypatch.setitem(graph_mail_client.Config.DEFAULTS, 'email.from_address', deployment)

    if sender:
        await graph_mail_client.send_mail(_app(), 'to@x.nl', 'subj', '<p>body</p>')
        assert urls == [f'{graph_mail_client.GRAPH_BASE_URL}/users/{sender}/sendMail']
    else:
        with pytest.raises(ValueError, match='No sender address'):
            await graph_mail_client.send_mail(_app(), 'to@x.nl', 'subj', '<p>body</p>')
        assert urls == []
