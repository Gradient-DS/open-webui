"""Back-channel logout resolves OIDC metadata and keys through the cached OAuth client (GHSA-3g9q-v48f-hh9w)."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import open_webui.utils.oauth as oauth_module
from open_webui.utils.oauth import OAuthManager

ISSUER = 'https://idp.example.test/tenant/v2.0'
CLIENT_ID = 'client-123'
KID = 'key-1'


class FakeClient:
    def __init__(self, jwks: dict):
        self.client_id = CLIENT_ID
        self._jwks = jwks
        self.metadata_calls = 0
        self.jwks_calls = 0

    async def load_server_metadata(self):
        self.metadata_calls += 1
        return {'issuer': ISSUER, 'jwks_uri': 'https://idp.example.test/keys'}

    async def fetch_jwk_set(self, force=False):
        self.jwks_calls += 1
        return self._jwks


@pytest.fixture
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def setup(monkeypatch, signing_key):
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
    public_jwk.update({'kid': KID, 'use': 'sig', 'alg': 'RS256'})
    client = FakeClient({'keys': [public_jwk]})
    monkeypatch.setattr(oauth_module, 'OAUTH_PROVIDERS', {'microsoft': {}})

    def no_network(*args, **kwargs):
        raise AssertionError('back-channel logout must not open its own HTTP session')

    monkeypatch.setattr(oauth_module.aiohttp, 'ClientSession', no_network)
    monkeypatch.setattr(jwt, 'PyJWKClient', no_network)

    manager = OAuthManager.__new__(OAuthManager)
    manager._clients = {'microsoft': client}
    return manager, client


def _request(token: str):
    async def form():
        return {'logout_token': token}

    return SimpleNamespace(form=form, app=SimpleNamespace(state=SimpleNamespace(redis=None)))


def _claims() -> dict:
    return {
        'iss': ISSUER,
        'aud': CLIENT_ID,
        'iat': int(time.time()),
        'sub': 'unknown-subject',
        'events': {'http://schemas.openid.net/event/backchannel-logout': {}},
    }


def _run(manager, token):
    return asyncio.run(manager.handle_backchannel_logout(_request(token)))


def test_token_without_kid_is_rejected_before_key_lookup(setup, signing_key):
    manager, client = setup
    token = jwt.encode(_claims(), signing_key, algorithm='RS256')

    response = _run(manager, token)

    assert response.status_code == 400
    assert client.jwks_calls == 0


def test_forged_signature_is_rejected_using_client_keys(setup):
    manager, client = setup
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode(_claims(), other_key, algorithm='RS256', headers={'kid': KID})

    for _ in range(3):
        assert _run(manager, token).status_code == 400

    assert client.metadata_calls == 3
    assert client.jwks_calls == 3


def test_unknown_kid_is_rejected(setup, signing_key):
    manager, _ = setup
    token = jwt.encode(_claims(), signing_key, algorithm='RS256', headers={'kid': 'other'})

    assert _run(manager, token).status_code == 400


def test_valid_token_for_unknown_user_is_accepted(setup, signing_key):
    manager, _ = setup
    token = jwt.encode(_claims(), signing_key, algorithm='RS256', headers={'kid': KID})

    assert _run(manager, token).status_code == 200
