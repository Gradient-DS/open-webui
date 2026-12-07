"""Private-stack opt-in affects seeding, the passes, and coverage."""

import re
from copy import deepcopy
from unittest.mock import Mock

import pytest

from .. import test_route_coverage as coverage
from . import plane, seeds


@pytest.mark.parametrize('value,expected', [(None, 'waive'), ('waive', 'waive'), ('drive', 'drive')])
def test_runtime_mode(monkeypatch, value, expected):
    monkeypatch.delenv('RUNTIME_SOEV_BACKED', raising=False)
    if value is not None:
        monkeypatch.setenv('RUNTIME_SOEV_BACKED', value)
    assert seeds.runtime_soev_backed() == expected


@pytest.mark.parametrize('value', ['', 'DRIVE', ' drive', 'waive ', 'true', 'off'])
def test_invalid_mode_fails_before_any_fixture_request(monkeypatch, value):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', value)
    client = Mock()
    with pytest.raises(ValueError, match='RUNTIME_SOEV_BACKED must be waive or drive'):
        seeds.resolve_parameters(client)
    client.request.assert_not_called()


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_all_soev_routes_use_the_shared_target_gate(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    for route in seeds.SOEV_BACKED:
        tally = plane.Seeding()
        path = route.split(' ', 1)[1]
        parameters = {(path, name): 'owned' for name in re.findall(r'\{([^}]+)\}', path)}
        target = plane._target(route, parameters, tally)
        assert (target is None) is (mode == 'waive'), route
        assert (route in tally.skipped) is (mode == 'waive'), route


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_real_seed_selection_has_no_disabled_dependencies(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    selected = seeds.selected_parameters()
    private = {p['key'] for p in seeds.SURFACE['parameter'] if p.get('backed_by') == 'soev-solutions'}
    assert {
        'knowledge',
        'knowledge_reset',
        'directory',
        'removable_knowledge',
        'update_knowledge',
        'cloud_connection',
        'cloud_authorize_connection',
        'cloud_family',
        'cloud_mail_connection',
        'cloud_mailbox_address',
        'cloud_knowledge',
        'cloud_schedule',
        'retry_schedule',
        'meeting',
        'platform_thread',
        'platform_thread_versions',
        'platform_thread_read',
        'thread_object',
        'assistant_skill',
    } == private
    selected_keys = {p['key'] for p in selected}
    assert selected_keys & private == (private if mode == 'drive' else set())
    assert {'file', 'model'} <= selected_keys
    assert all(set(seeds._dependencies(p)) <= selected_keys for p in selected)


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_platform_thread_seed_reuses_the_admin_owned_meeting(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    surface = {
        'parameter': [
            p
            for p in seeds.SURFACE['parameter']
            if p['key'] in {'meeting', 'platform_thread', 'platform_thread_versions', 'platform_thread_read'}
        ],
        'field': [p for p in seeds.SURFACE['field'] if p['route'] == 'POST /api/v1/threads/{thread_id}/read'],
    }
    # The object download also needs an uploaded object: its own seed is tested below.
    paths = {path for path in seeds.SPEC['paths'] if path.startswith('/api/v1/threads/') and '{object_id}' not in path}
    spec = {'paths': {path: seeds.SPEC['paths'][path] for path in paths}}
    client, admin = Mock(), Mock()
    request = Mock(return_value={'id': 'fictional-meeting-thread'})
    monkeypatch.setattr(seeds.SeedContext, 'request', request)

    resolved = seeds.resolve_parameters(client, admin=admin, surface=surface, spec=spec)

    assert not resolved.failures and not resolved.blocked
    if mode == 'waive':
        request.assert_not_called()
        assert resolved == {}
        assert resolved.fields == {}
    else:
        request.assert_called_once()
        assert request.call_args.args == ('POST', '/api/v1/meetings')
        assert request.call_args.kwargs['actor'] is client
        assert resolved == {(path, 'thread_id'): 'fictional-meeting-thread' for path in paths}
        assert resolved.fields == {
            'POST /api/v1/threads/{thread_id}/read': {'headers': {'Content-Type': 'application/json'}}
        }


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_thread_object_seed_uploads_meeting_audio_into_the_owner_meeting(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    surface = {
        'parameter': [
            p for p in seeds.SURFACE['parameter'] if p['key'] in {'meeting', 'platform_thread', 'thread_object'}
        ],
        'field': [],
    }
    path = '/api/v1/threads/{thread_id}/objects/{object_id}'
    spec = {'paths': {path: seeds.SPEC['paths'][path]}}
    client, admin = Mock(), Mock()
    object_id = 'c' * 32
    request = Mock(side_effect=[{'id': 'fictional-meeting-thread'}, {'id': object_id}])
    monkeypatch.setattr(seeds.SeedContext, 'request', request)

    resolved = seeds.resolve_parameters(client, admin=admin, surface=surface, spec=spec)

    assert not resolved.failures and not resolved.blocked
    if mode == 'waive':
        request.assert_not_called()
        assert resolved == {}
    else:
        meeting, upload = request.call_args_list
        assert meeting.args == ('POST', '/api/v1/meetings')
        assert upload.args == ('POST', '/api/v1/meetings/audio')
        assert upload.kwargs['actor'] is client and meeting.kwargs['actor'] is client
        assert upload.kwargs['params']['thread_id'] == 'fictional-meeting-thread'
        assert upload.kwargs['data'].startswith(b'RIFF')
        assert resolved == {(path, 'thread_id'): 'fictional-meeting-thread', (path, 'object_id'): object_id}


def test_thread_object_seed_refuses_an_upload_that_names_no_object(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    ctx = seeds.SeedContext(Mock(), Mock(), seeds.SURFACE)
    ctx.values['meeting'] = 'fictional-meeting-thread'
    monkeypatch.setattr(seeds.SeedContext, 'request', Mock(return_value={'id': 'not-an-object'}))
    with pytest.raises(RuntimeError, match='named no thread object'):
        seeds.seed_thread_object(ctx, {'key': 'thread_object'})


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_private_seeders_and_field_setup_never_run_in_waive_mode(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    monkeypatch.delenv('CI_PLATFORM_FIXTURE_URL', raising=False)
    monkeypatch.delenv('CI_PLATFORM_FIXTURE_KEY', raising=False)
    surface = {
        'parameter': [
            {'key': 'local', 'name': 'id', 'prefix': '/local/{id}', 'via': 'POST /local', 'extract': 'id'},
            {
                'key': 'private',
                'name': 'id',
                'prefix': '/private/{id}',
                'backed_by': 'soev-solutions',
                'seeded_by': 'seed_cloud_connection',
                'depends_on': [],
                'provides': ['cloud_grant'],
            },
            {
                'key': 'alias',
                'name': 'id',
                'prefix': '/alias/{id}',
                'same_as': 'private',
                'backed_by': 'soev-solutions',
            },
        ],
        'field': [
            {
                'route': 'POST /private/{id}',
                'backed_by': 'soev-solutions',
                'json': {'grant': '{cloud_grant}'},
                'setup': [{'via': 'POST /private/{private}/setup'}],
            }
        ],
    }
    request = Mock(return_value={'id': 'local-id'})
    monkeypatch.setattr(seeds.SeedContext, 'request', request)

    def private_seeder(ctx, parameter):
        ctx.provide(parameter, 'cloud_grant', 'grant')
        return 'private-id'

    seeder = Mock(side_effect=private_seeder)
    monkeypatch.setitem(seeds._SEEDERS, 'seed_cloud_connection', seeder)
    spec = {'paths': {p['prefix']: {'post': {}} for p in surface['parameter']}}
    resolved = seeds.resolve_parameters(Mock(), surface=surface, spec=spec)
    assert resolved['/local/{id}', 'id'] == 'local-id'
    assert not resolved.failures and not resolved.blocked
    if mode == 'waive':
        seeder.assert_not_called()
        assert request.call_count == 1
        assert resolved.fields == {}
        assert len(resolved) == 1
    else:
        seeder.assert_called_once()
        assert request.call_count == 2
        assert resolved['/alias/{id}', 'id'] == 'private-id'
        assert resolved.fields['POST /private/{id}']['json'] == {'grant': 'grant'}


def test_unmarked_dependency_on_a_private_seed_is_a_declaration_error(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'waive')
    surface = deepcopy(seeds.SURFACE)
    next(p for p in surface['parameter'] if p['key'] == 'directory').pop('backed_by')
    with pytest.raises(ValueError, match='directory: dependencies disabled'):
        seeds.selected_parameters(surface)


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_coverage_gate_requires_private_hits_only_in_drive_mode(monkeypatch, tmp_path, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    waivers = tmp_path / 'waivers.toml'
    waivers.write_text("""
[[waived]]
id = "GET /private"
backed_by = "soev-solutions"
reason = "Private service"
[[waived]]
id = "GET /other"
reason = "Unrelated waiver"
""")
    monkeypatch.setattr(coverage, 'WAIVERS', waivers)
    monkeypatch.setattr(coverage, 'operations', lambda: {'GET /private', 'GET /local', 'GET /other'})
    hits = {'hits': ['GET /local']}
    monkeypatch.setattr(coverage, 'evidence', lambda: hits)
    assert 'GET /other' in coverage.waivers()
    if mode == 'waive':
        coverage.assert_every_route_is_driven_or_waived()
        coverage.assert_no_waiver_covers_a_route_the_plane_actually_reached()
        hits['hits'].append('GET /private')
        with pytest.raises(AssertionError, match='waived but actually driven'):
            coverage.assert_no_waiver_covers_a_route_the_plane_actually_reached()
    else:
        with pytest.raises(AssertionError, match='GET /private'):
            coverage.assert_every_route_is_driven_or_waived()
        hits['hits'].append('GET /private')
        coverage.assert_every_route_is_driven_or_waived()
        coverage.assert_no_waiver_covers_a_route_the_plane_actually_reached()
        hits['hits'].append('GET /other')
        with pytest.raises(AssertionError, match='GET /other'):
            coverage.assert_no_waiver_covers_a_route_the_plane_actually_reached()


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_local_embedding_routes_are_retired_in_both_modes(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    routes = {'POST /api/embeddings', 'POST /api/v1/embeddings'}
    assert not routes & (set(plane.operations()) | coverage.waivers().keys())


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_function_and_tool_targets_are_retired_in_both_modes(monkeypatch, mode):
    from . import crossuser

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    retired = set(seeds.SURFACE['retired_product']['routes'])
    assert not retired & (set(seeds.ordinary_targets()) | crossuser.expected_refusals().keys())
    assert not {'active_function', 'action', 'tool'} & {p['key'] for p in seeds.SURFACE['parameter']}


def test_v2_function_waivers_match_observed_http_refusals_for_every_mounted_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from open_webui import config, env
    from open_webui.routers import functions

    from . import crossuser
    from .client import entered_the_handler

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    monkeypatch.setattr(env, 'AGENT_API_ENABLED', True)
    monkeypatch.setattr(config, 'SOEV_API_URL', 'https://platform.example.invalid')
    app = FastAPI()
    app.include_router(functions.router, prefix='/api/v1/functions')
    declaration = {'status': 403, 'detail': 'Custom functions are disabled under v2'}
    observed = set()
    with TestClient(app) as client:
        for route in app.routes:
            if not route.path.startswith('/api/v1/functions/'):
                continue
            for method in route.methods:
                operation = f'{method} {route.path}'
                response = client.request(method, route.path.replace('{id}', 'fictional-function'), json={})
                assert crossuser.refused_as_expected(declaration, response.status_code, response.text)
                assert not entered_the_handler(response)
                observed.add(operation)
    functions_in_spec = {r for r in plane.operations() if r.split(' ', 1)[1].startswith('/api/v1/functions/')}
    assert len(observed) == 4
    assert not functions_in_spec
    assert not observed & coverage.waivers().keys()


@pytest.mark.parametrize('actor', ['admin', 'user', 'intruder'])
def test_v2_action_refuses_every_actor_before_local_dispatch(monkeypatch, actor):
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient
    from open_webui.soev import threads
    from open_webui.utils import actions
    from open_webui.utils.auth import get_verified_user

    from . import crossuser

    main = import_module('open_webui.main')
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    monkeypatch.setattr(threads, 'enabled', lambda: True)
    monkeypatch.setattr(actions, 'ENABLE_PLUGINS', True)
    lookup = AsyncMock(return_value=None)
    ownership = AsyncMock()
    monkeypatch.setattr(actions.Functions, 'get_function_by_id', lookup)
    monkeypatch.setattr(main, 'verify_chat_ownership', ownership)
    app = FastAPI()
    app.add_exception_handler(
        threads.ThreadError,
        lambda request, error: JSONResponse(status_code=error.status, content={'state': error.state}),
    )
    app.add_api_route('/api/chat/actions/{action_id}', main.chat_action, methods=['POST'])
    user = SimpleNamespace(id=f'fictional-{actor}', role='admin' if actor == 'admin' else 'user')
    app.dependency_overrides[get_verified_user] = lambda: user
    with TestClient(app) as client:
        response = client.post(
            '/api/chat/actions/fictional-action', json={'chat_id': 'fictional-chat', 'model': 'fictional-model'}
        )
    declaration = {'all_actors': True, 'status': 409, 'detail': 'unavailable', 'json': {'state': 'unavailable'}}
    assert declaration['all_actors'] and declaration['json'] == {'state': 'unavailable'}
    assert crossuser.refused_as_expected(declaration, response.status_code, response.text)
    ownership.assert_not_awaited()
    lookup.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('actor', ['admin', 'user', 'intruder'])
async def test_v2_legacy_share_access_update_refuses_every_logged_in_actor(monkeypatch, actor):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from open_webui.soev import acting, thread_sharing, threads
    from starlette.requests import Request

    from . import crossuser

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    token = AsyncMock(return_value='fictional-login')
    monkeypatch.setattr(acting, 'user_token', token)
    request = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/chats/shared/fictional-chat/access/update'})
    with pytest.raises(threads.ThreadError) as error:
        await thread_sharing.dispatch(
            None, request, SimpleNamespace(id=f'fictional-{actor}'), '/shared/{id}/access/update'
        )
    declaration = crossuser.expected_refusals()['POST /api/v1/chats/shared/{id}/access/update']
    assert declaration['all_actors'] and declaration['json'] == {'state': 'unavailable'}
    assert crossuser.refused_as_expected(declaration, error.value.status, json.dumps({'state': error.value.state}))
    token.assert_awaited_once()


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_retired_approval_has_no_route_or_sweep_control(monkeypatch, mode):
    from . import crossuser

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    route = 'POST /api/v1/chats/{id}/messages/{message_id}/resolve'
    assert route not in plane.operations()
    assert route not in coverage.waivers()
    assert route not in crossuser.expected_refusals()


def test_fanout_controls_require_the_platform_without_new_waivers():
    routes = {'GET /api/v1/chats/', 'GET /api/v1/chats/list', 'GET /api/v1/chats/{id}'}
    fields = [entry for entry in seeds.SURFACE['field'] if entry['route'] in routes]
    assert len(fields) == 3
    assert all(entry['backed_by'] == 'soev-solutions' for entry in fields)
    assert not routes & set(seeds.SOEV_BACKED)


def test_tool_oauth_has_no_seed_or_refusal_control():
    from . import crossuser

    route = 'GET /oauth/clients/{client_id}/authorize'
    assert route not in seeds.ordinary_targets()
    assert route not in crossuser.expected_refusals()
    assert route not in coverage.waivers()


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_retired_product_routes_are_absent_in_both_sweep_modes(monkeypatch, mode):
    from . import crossuser

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    retired = set(seeds.SURFACE['retired_product']['routes'])
    assert not retired & (set(plane.operations()) | coverage.waivers().keys() | crossuser.expected_refusals().keys())


@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_file_upload_and_local_media_controls_stay_driven(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    route = 'POST /api/v1/files/'
    assert route not in seeds.SOEV_BACKED
    assert route in seeds.ordinary_targets()
    for suffix in ('content', 'content/{file_name}'):
        path = '/api/v1/files/{id}/' + suffix
        assert f'GET {path}' in seeds.ordinary_targets()


def test_sealed_ci_keeps_svg_control_without_faking_the_platform_variant(monkeypatch):
    from . import crossuser
    from types import SimpleNamespace

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'waive')
    request = Mock(side_effect=AssertionError('No platform service in this repository CI'))
    monkeypatch.setattr(crossuser, '_request', request)
    crossuser.drive_content_variants(
        crossuser.Authorization(plane.Seeding()), SimpleNamespace(), seeds.Resolved(), seeds.SURFACE, ()
    )
    request.assert_not_called()
    assert 'GET /api/v1/files/{id}/content' in seeds.ordinary_targets()


# [Gradient] The sealed stack has no platform; private mode must exercise discovery.
@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_tool_source_discovery_uses_the_platform_mode_boundary(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    route = 'GET /api/v1/tool-sources'
    assert route in seeds.SOEV_BACKED
    assert seeds.route_waived(route) is (mode == 'waive')
    assert (route in seeds.ordinary_targets()) is (mode == 'drive')


# [Gradient] Personal MCP servers are listed through soev-api only: private mode drives the list.
@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_personal_server_list_uses_the_platform_mode_boundary(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    route = 'GET /api/v1/cloud-sync/mcp-servers'
    assert route in seeds.SOEV_BACKED
    assert seeds.route_waived(route) is (mode == 'waive')
    assert (route in seeds.ordinary_targets()) is (mode == 'drive')


# [Claude] GRA-892: the answer reaches soev-api only; private mode drives it, public CI waives it.
@pytest.mark.parametrize('mode', ['waive', 'drive'])
def test_question_answer_uses_the_platform_mode_boundary(monkeypatch, mode):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', mode)
    route = 'POST /api/v1/chats/{id}/messages/{message_id}/answer'
    assert route in seeds.SOEV_BACKED
    assert seeds.route_waived(route) is (mode == 'waive')
    assert (route in seeds.ordinary_targets()) is (mode == 'drive')
