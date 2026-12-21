"""A slow name lookup for a webhook address never holds the event loop."""

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from open_webui import events
from open_webui.utils import notifications

LOOKUP_SECONDS = 0.5


@pytest.fixture
def slow_lookup(monkeypatch):
    """Stand in for a name server that answers late; records the thread each check ran on."""
    threads = []

    def validate_url(url):
        threads.append(threading.current_thread())
        time.sleep(LOOKUP_SECONDS)
        return True

    monkeypatch.setattr(notifications, 'validate_url', validate_url)
    monkeypatch.setattr(events, 'validate_url', validate_url)
    return threads


async def _longest_stall_during(operation) -> float:
    """The longest gap between two turns of the event loop while *operation* runs."""
    longest = 0.0
    finished = asyncio.Event()

    async def heartbeat():
        nonlocal longest
        last = time.monotonic()
        while not finished.is_set():
            await asyncio.sleep(0.01)
            now = time.monotonic()
            longest = max(longest, now - last)
            last = now

    pulse = asyncio.create_task(heartbeat())
    await asyncio.sleep(0)
    try:
        await asyncio.wait_for(operation, timeout=5)
    finally:
        finished.set()
        await pulse
    return longest


@pytest.fixture
def stored_user(monkeypatch):
    """One user whose settings live in memory instead of the database."""
    user = SimpleNamespace(id='user', settings={})

    async def get_user_by_id(user_id):
        return user

    async def update_user_settings_by_id(user_id, updated):
        user.settings = {**user.settings, **updated}
        return user

    monkeypatch.setattr(notifications.Users, 'get_user_by_id', get_user_by_id)
    monkeypatch.setattr(notifications.Users, 'update_user_settings_by_id', update_user_settings_by_id)
    return user


@pytest.mark.asyncio
async def test_saving_a_notification_target_checks_its_address_off_the_event_loop(stored_user, slow_lookup):
    stall = await _longest_stall_during(
        notifications.create_target('user', {'type': 'webhook', 'config': {'url': 'https://hooks.example.com/a'}})
    )
    assert stall < LOOKUP_SECONDS / 2
    target = stored_user.settings['notifications']['targets'][0]

    stall = await _longest_stall_during(
        notifications.update_target('user', target['id'], {'config': {'url': 'https://hooks.example.com/b'}})
    )
    assert stall < LOOKUP_SECONDS / 2
    assert stored_user.settings['notifications']['targets'][0]['config']['url'] == 'https://hooks.example.com/b'
    assert len(slow_lookup) == 2 and threading.main_thread() not in slow_lookup


@pytest.mark.asyncio
async def test_a_legacy_webhook_address_is_checked_off_the_event_loop(stored_user, slow_lookup):
    stored_user.settings = {'notifications': {'webhook_url': 'https://hooks.example.com/a'}}
    stall = await _longest_stall_during(notifications.list_targets('user'))
    assert stall < LOOKUP_SECONDS / 2
    assert stored_user.settings['notifications']['targets'][0]['config']['url'] == 'https://hooks.example.com/a'
    assert len(slow_lookup) == 1 and threading.main_thread() not in slow_lookup


@pytest.mark.asyncio
async def test_saving_an_event_webhook_checks_its_address_off_the_event_loop(monkeypatch, slow_lookup):
    async def get_event_webhooks():
        return []

    async def upsert(value):
        return None

    monkeypatch.setattr(events, 'get_event_webhooks', get_event_webhooks)
    monkeypatch.setattr(events.Config, 'upsert', upsert)
    stall = await _longest_stall_during(
        events.upsert_event_webhook({'name': 'hook', 'url': 'https://hooks.example.com/a', 'events': []})
    )
    assert stall < LOOKUP_SECONDS / 2
    assert len(slow_lookup) == 1 and threading.main_thread() not in slow_lookup
