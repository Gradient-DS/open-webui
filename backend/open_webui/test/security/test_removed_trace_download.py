"""[Gradient] The retired agent trace download stays gone: retired trace exports never disclose stored events."""

from importlib.util import find_spec

PREFIX = '/api/v1/agent-threads'


def test_nothing_is_mounted_under_the_agent_threads_prefix():
    from open_webui.main import app

    paths = {getattr(route, 'path', '') for route in app.routes}
    assert not {path for path in paths if path == PREFIX or path.startswith(f'{PREFIX}/')}


def test_the_trace_download_router_and_its_flag_are_gone():
    from open_webui import config

    assert find_spec('open_webui.routers.agent_threads') is None
    assert not hasattr(config, 'ENABLE_AGENT_TRACE_DOWNLOAD')
