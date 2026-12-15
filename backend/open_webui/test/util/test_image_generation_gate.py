"""A client-supplied image_generation flag is honoured only when enabled and permitted (GHSA-g423-grf7-98rv)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from open_webui.utils import middleware

USER = SimpleNamespace(id='user-1', role='user')
ADMIN = SimpleNamespace(id='admin-1', role='admin')


@pytest.fixture
def config(monkeypatch):
    values = {'image_generation.enable': True, 'images.edit.enable': False, 'user.permissions': {}}

    async def get(key, default=None):
        return values.get(key, default)

    monkeypatch.setattr(middleware.Config, 'get', get)
    return values


@pytest.fixture
def permission(monkeypatch):
    granted = {'value': True}

    async def has_permission(user_id, key, permissions):
        assert key == 'features.image_generation'
        return granted['value']

    monkeypatch.setattr(middleware, 'has_permission', has_permission)
    return granted


def test_permitted_when_enabled_and_granted(config, permission):
    assert asyncio.run(middleware.image_generation_permitted(USER)) is True


def test_refused_when_generation_disabled(config, permission):
    config['image_generation.enable'] = False
    assert asyncio.run(middleware.image_generation_permitted(USER)) is False
    assert asyncio.run(middleware.image_generation_permitted(ADMIN)) is False


def test_refused_without_permission(config, permission):
    permission['value'] = False
    assert asyncio.run(middleware.image_generation_permitted(USER)) is False


def test_admin_needs_no_permission(config, permission):
    permission['value'] = False
    assert asyncio.run(middleware.image_generation_permitted(ADMIN)) is True


def test_handler_does_nothing_when_generation_disabled(config, monkeypatch):
    config['image_generation.enable'] = False
    events = []

    async def emit(event):
        events.append(event)

    async def fail(**kwargs):
        raise AssertionError('no provider call when image generation is disabled')

    monkeypatch.setattr(middleware, 'image_generations', fail)
    form_data = {'model': 'm', 'messages': [{'role': 'user', 'content': 'draw a cat'}]}
    extra_params = {'__metadata__': {'chat_id': 'local:abc'}, '__event_emitter__': emit}

    result = asyncio.run(middleware.chat_image_generation_handler(None, form_data, extra_params, USER))

    assert result is form_data
    assert events == []


class _StopAfterRouting(Exception):
    pass


class _Model(dict):
    def get(self, *args, **kwargs):
        raise _StopAfterRouting


def _route_after_payload(user) -> bool:
    metadata = {'chat_id': 'chat-1', 'route_to_agent': True}
    form_data = {'features': {'image_generation': True}, 'messages': []}
    with pytest.raises(_StopAfterRouting):
        asyncio.run(middleware.process_chat_payload(None, form_data, user, metadata, _Model()))
    return metadata['route_to_agent']


def test_flag_bypasses_agent_only_when_permitted(config, permission):
    assert _route_after_payload(USER) is False


def test_flag_keeps_agent_route_when_generation_disabled(config, permission):
    config['image_generation.enable'] = False
    assert _route_after_payload(USER) is True
    assert _route_after_payload(ADMIN) is True


def test_flag_keeps_agent_route_without_permission(config, permission):
    permission['value'] = False
    assert _route_after_payload(USER) is True
