"""A saved channel automation runs only while its owner may still use Channels."""

from types import SimpleNamespace

import pytest

from .conftest import deny_feature


class Posted(Exception):
    pass


@pytest.fixture
def run(seeded, monkeypatch):
    from open_webui.routers import channels
    from open_webui.utils import automations

    async def post(*args, **kwargs):
        raise Posted

    monkeypatch.setattr(channels, 'new_message_handler', post)
    monkeypatch.setattr(automations, '_build_request', lambda app, token=None: None)
    app = SimpleNamespace(state=SimpleNamespace(MODELS={}))
    automation = SimpleNamespace(id='saved', name='saved', data={'target': {'type': 'channel', 'channel_id': 'target'}})

    def run(principal):
        user = SimpleNamespace(id=principal, role='admin' if principal == 'admin' else 'user')
        seeded.run(automations._execute_channel_automation, app, automation, user, 'prompt', 'model', 'token')

    return run


def test_a_saved_channel_automation_stops_when_channels_is_denied(seeded, run):
    with pytest.raises(Posted):
        run('writer')

    deny_feature(seeded, 'channels')
    with pytest.raises(ValueError, match='no longer permitted'):
        run('writer')
    with pytest.raises(Posted):
        run('admin')
