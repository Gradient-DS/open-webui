import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from . import configuration, plane, seeds
from .hits_path import hits_path


def response(status=200, body=None):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(body).encode()
    result._content_consumed = True
    return result


@pytest.fixture(autouse=True)
def isolated_unit_test(request, monkeypatch, tmp_path):
    monkeypatch.setattr(plane, '_PASSES', {})
    monkeypatch.setattr(plane, 'preserve_configuration', lambda *a, **kw: nullcontext())
    monkeypatch.setenv('ROUTE_HITS_PATH', str(tmp_path / 'hits.json'))
    monkeypatch.delenv('ATTACK_FULL_CORPUS', raising=False)

    def no_http(*args, **kwargs):
        pytest.fail('Offline plane tests must not send HTTP')

    monkeypatch.setattr(requests.Session, 'request', no_http)


@pytest.mark.parametrize(
    ('fields', 'expected'),
    [
        ([], {}),
        (['a'], {'a': 'hostile'}),
        (['a.b'], {'a': {'b': 'hostile'}}),
        (['a[]'], {'a': ['hostile']}),
        (['a[].b'], {'a': [{'b': 'hostile'}]}),
        (['a[].b', 'a[].c'], {'a': [{'b': 'hostile', 'c': 'hostile'}]}),
        (['a.b[].c[]'], {'a': {'b': [{'c': ['hostile']}]}}),
        (['[].a', '[].b'], [{'a': 'hostile', 'b': 'hostile'}]),
        (['a', 'a.b'], {'a': {'b': 'hostile'}}),
        (['a[]', 'a[].b'], {'a': [{'b': 'hostile'}]}),
        (['a', 'a[].b'], {'a': [{'b': 'hostile'}]}),
    ],
)
def test_body_shapes_and_union_container_precedence(fields, expected):
    assert plane._body_for(fields, 'hostile') == expected
    assert plane._body_for(list(reversed(fields)), 'hostile') == expected


def test_body_builder_can_plant_each_derived_field():
    fields = plane.writable_string_fields(seeds.SPEC)
    assert (len(fields), sum(map(len, fields.values()))) == (88, 915)
    for names in fields.values():
        for name in names:
            assert plane._contains(plane._body_for([name], 'hostile'), name, 'hostile'), name


@pytest.mark.parametrize(
    ('status', 'body', 'entered'),
    [
        (200, {'ok': True}, True),
        (201, {'rejectedCount': 63}, True),
        (204, '', True),
        (200, {'requires_2fa': True}, False),
        (200, {'requires_2fa_setup': True}, False),
        (302, {}, False),
        (400, {'detail': 'Application refusal'}, True),
        (401, {'detail': 'Not authenticated'}, False),
        (401, {'detail': 'Invalid token'}, False),
        (401, {'detail': '401 Unauthorized'}, False),
        (403, {'detail': '2FA verification required'}, False),
        (403, {'detail': 'Application refusal'}, True),
        (404, {'detail': 'Resource missing inside the handler'}, False),
        (405, {}, False),
        (422, {'detail': [{'loc': ['body', 'name'], 'msg': 'Required'}]}, False),
        (422, {'detail': 'Application refusal'}, True),
        (429, {'detail': 'API rate limit exceeded'}, False),
        (500, 'Internal Server Error', True),
    ],
)
def test_record_uses_client_classification(status, body, entered):
    route = 'POST /synthetic'
    assert plane.record(route, status, body) is entered
    tally = plane._PASSES['manual']
    assert tally.statuses == {route: {status: 1}}
    assert (route in tally.entered) is entered
    assert (route in plane.unentered_routes('manual')) is not entered


def test_record_delegates_original_response_and_preserves_bearer_probe(monkeypatch):
    result = response(401, {'detail': '401 Unauthorized'})
    result._attack_bearer_valid = True
    classifier = Mock(wraps=plane.transport.entered_the_handler)
    monkeypatch.setattr(plane.transport, 'entered_the_handler', classifier)
    assert plane.record('GET /guarded', 401, result)
    classifier.assert_called_once_with(result)


def test_long_validation_body_is_classified_before_diagnostic_truncation():
    body = json.dumps({'detail': [{'msg': 'x' * 1000}]})
    assert not plane.record('POST /validate', 422, body)


def test_404_never_enters_any_pass_or_hits_file():
    for name in ('seeding', 'drive'):
        assert not plane.record('GET /missing', 404, {}, pass_name=name)
        assert plane.unentered_routes(name) == {'GET /missing': 404}
    plane.flush_hits()
    data = json.loads(hits_path().read_text())
    assert data['hits'] == []
    assert data['passes']['drive']['statuses'] == {'GET /missing': {'404': 1}}


def test_later_pass_cannot_vouch_for_seeding_and_later_entry_clears_only_its_pass():
    plane.record('POST /item', 422, {'detail': []}, pass_name='seeding')
    plane.record('POST /item', 200, {}, pass_name='drive')
    assert plane.unentered_routes('seeding') == {'POST /item': 422}
    assert plane.unentered_routes('drive') == {}
    plane.record('POST /item', 400, {'detail': 'Business refusal'}, pass_name='seeding')
    assert plane.unentered_routes('seeding') == {}


def test_artefact_contains_pass_evidence_without_importing_corpus_for_its_path(tmp_path):
    plane.record('GET /ok', 200, {}, pass_name='drive')
    plane.record('GET /blocked', 401, {'detail': 'Not authenticated'}, pass_name='drive')
    plane.flush_hits()
    data = json.loads(hits_path().read_text())
    assert data['hits'] == ['GET /ok']
    assert data['passes']['drive']['unentered'] == {'GET /blocked': 401}
    module = Path(plane.__file__).with_name('hits_path.py')
    script = """
import runpy, sys
module = runpy.run_path(sys.argv[1])
assert str(module['hits_path']()) == sys.argv[2]
assert 'hostile_corpus' not in sys.modules
assert 'openapi_surface' not in sys.modules
assert 'requests' not in sys.modules
"""
    subprocess.run([sys.executable, '-I', '-S', '-c', script, str(module), str(hits_path())], check=True)


def test_hits_path_defaults_to_tempfile(monkeypatch):
    import tempfile

    monkeypatch.delenv('ROUTE_HITS_PATH')
    assert hits_path() == Path(tempfile.gettempdir()) / 'route-hits.json'


def tiny_spec(routes, fields=('a', 'b', 'c')):
    spec = {'paths': {}}
    for route in routes:
        method, path = route.split(' ', 1)
        spec['paths'].setdefault(path, {})[method.lower()] = {
            'requestBody': {
                'content': {
                    'application/json': {
                        'schema': {
                            'type': 'object',
                            'properties': {name: {'type': 'string'} for name in fields},
                        }
                    }
                }
            },
        }
    return spec


def fake_client(status=200):
    client = Mock(spec=plane.transport.AttackClient)
    client.request.side_effect = lambda *args, **kwargs: response(status)
    return client


@pytest.mark.parametrize('status', [201, 400, 422, 500])
def test_all_fields_single_on_rejection_and_unconditional_leave_one_out(status):
    client = fake_client(status)
    result = plane.seed_every_writable_field(client, {}, spec=tiny_spec(['POST /item']), payloads=['hostile'])
    bodies = [call.kwargs['json'] for call in client.request.call_args_list]
    expected = [{'a': 'hostile', 'b': 'hostile', 'c': 'hostile'}]
    if status >= 400:
        expected += [{name: 'hostile'} for name in ('a', 'b', 'c')]
    expected += [{'b': 'hostile', 'c': 'hostile'}, {'a': 'hostile', 'c': 'hostile'}, {'a': 'hostile', 'b': 'hostile'}]
    assert bodies == expected
    assert result.statuses == {'POST /item': {status: len(expected)}}
    assert bool(result.crashes) is (status == 500)


def test_leave_one_out_runs_even_for_one_field_and_success():
    client = fake_client(201)
    plane.seed_every_writable_field(client, {}, spec=tiny_spec(['POST /item'], ['a']), payloads=['hostile'])
    assert [call.kwargs['json'] for call in client.request.call_args_list] == [{'a': 'hostile'}, {}]


def test_union_scalar_is_driven_individually_even_if_structured_body_succeeds(monkeypatch):
    monkeypatch.setattr(plane, 'writable_string_fields', lambda spec: {'POST /item': ['a', 'a.b']})
    client = fake_client(201)
    plane.seed_every_writable_field(client, {}, payloads=['hostile'])
    assert [call.kwargs['json'] for call in client.request.call_args_list] == [
        {'a': {'b': 'hostile'}},
        {'a': 'hostile'},
        {'a': {'b': 'hostile'}},
        {'a': 'hostile'},
    ]


def test_sampling_is_route_seeded_field_stable_and_full_mode_covers_cross_product():
    payloads = tuple(f'payload-{i}' for i in range(63))
    fields = ['a', 'b', 'c']
    first = list(plane._payload_batches('POST /one', fields, payloads, full=False))
    assert first == list(plane._payload_batches('POST /one', fields[::-1], payloads, full=False))
    assert first != list(plane._payload_batches('POST /two', fields, payloads, full=False))
    assert first[0].keys() == set(fields)
    assert set(first[0].values()) <= set(payloads)
    full = list(plane._payload_batches('POST /one', fields, payloads, full=True))
    assert len(full) == 63
    assert all({batch[name] for batch in full} == set(payloads) for name in fields)


def test_sampling_is_identical_across_process_hash_seeds():
    script = """
import json, sys
sys.path.insert(0, sys.argv[1])
from attack.plane import _payload_batches
print(json.dumps(list(_payload_batches('POST /item', ['a', 'b'], list(range(63)), full=False))))
"""
    outputs = [
        subprocess.check_output(
            [sys.executable, '-c', script, str(Path(plane.__file__).parents[1])],
            env={**os.environ, 'PYTHONHASHSEED': seed},
            text=True,
        )
        for seed in ('1', '42')
    ]
    assert outputs[0] == outputs[1]


def test_full_environment_changes_content_breadth_but_not_route_coverage(monkeypatch):
    spec = tiny_spec(['POST /one', 'POST /two'], ['a', 'b'])
    sampled = plane.seed_every_writable_field(fake_client(), {}, spec=spec, payloads=['x', 'y'])
    monkeypatch.setenv('ATTACK_FULL_CORPUS', '1')
    full = plane.seed_every_writable_field(fake_client(), {}, spec=spec, payloads=['x', 'y'])
    assert sampled.expected == full.expected == sampled.entered.keys() == full.entered.keys()
    assert sampled.statuses == {route: {200: 3} for route in sampled.expected}
    assert full.statuses == {route: {200: 6} for route in full.expected}


def test_empty_corpus_is_an_error():
    with pytest.raises(ValueError, match='empty corpus'):
        plane.seed_every_writable_field(fake_client(), {}, spec=tiny_spec(['POST /item']), payloads=[])


def test_order_reads_then_writes_then_deletes_then_destructive():
    destructive = 'POST /api/v1/auths/signout'
    routes = ['DELETE /a', destructive, 'POST /a', 'PUT /a', 'PATCH /a', 'GET /z', 'HEAD /z', 'OPTIONS /z', 'TRACE /z']
    assert plane.operations(tiny_spec(routes)) == [
        'GET /z',
        'HEAD /z',
        'OPTIONS /z',
        'TRACE /z',
        'PATCH /a',
        'POST /a',
        'PUT /a',
        'DELETE /a',
        destructive,
    ]
    assert len(plane.operations()) == 296
    assert set(plane.operations()[-len(seeds.DESTRUCTIVE) :]) == seeds.DESTRUCTIVE.keys()


@pytest.mark.parametrize('path', ['/api/v1/chats/{id}/share', '/api/v1/chats/shared/{id}/access'])
def test_chat_share_access_is_driven_as_a_read_of_the_owned_chat(path):
    route = f'GET {path}'
    spec = {'paths': {path: {'get': seeds.SPEC['paths'][path]['get']}}}
    client = fake_client()
    assert plane._read_before_destroy(route)[0] == 0
    assert route in seeds.ordinary_targets()
    assert route not in seeds.DESTRUCTIVE
    outcomes = plane.drive_every_route(client, {(path, 'id'): 'owned-chat'}, spec=spec)
    client.request.assert_called_once_with('GET', path.replace('{id}', 'owned-chat'))
    assert outcomes[route].entered


@pytest.mark.parametrize('pass_name', ['seeding', 'drive'])
def test_destructive_requests_run_last_with_a_new_throwaway_each_time(monkeypatch, pass_name):
    destructive = 'POST /api/v1/auths/signout'
    spec = tiny_spec([destructive, 'POST /ordinary'], ['a', 'b'])
    calls, throwaways = [], []
    main = fake_client()

    def send(actor, method, path, **kwargs):
        calls.append((actor, path, kwargs))
        if path == '/api/v1/auths/signout':
            assert actor is not main
            assert sum(previous is actor for previous, _, _ in calls) == 1
        return response(400)

    def create(admin):
        assert admin is main
        actor = fake_client()
        actor.request.side_effect = lambda *args, **kwargs: send(actor, *args, **kwargs)
        throwaways.append(actor)
        return actor

    main.request.side_effect = lambda *args, **kwargs: send(main, *args, **kwargs)
    monkeypatch.setattr(plane, '_throwaway', create)
    if pass_name == 'seeding':
        plane.seed_every_writable_field(main, {}, spec=spec, payloads=['x', 'y'], full=True)
        assert len(throwaways) == 10  # all + two singles + two omissions, for each payload
    else:
        plane.drive_every_route(main, {}, spec=spec)
        assert len(throwaways) == 1
    first_destructive = next(i for i, (_, path, _) in enumerate(calls) if path != '/ordinary')
    assert all(path != '/ordinary' for _, path, _ in calls[first_destructive:])
    for actor in throwaways:
        actor.close.assert_called_once_with()


def test_throwaway_creation_uses_existing_client_session_validation(monkeypatch):
    admin, actor = fake_client(), Mock()
    factory = Mock(return_value=actor)
    monkeypatch.setattr(plane, 'create_oidc_identity', factory)
    assert plane._throwaway(admin) is actor
    call = factory.call_args
    assert call.args == (admin,)
    assert call.kwargs['role'] == 'user'
    assert call.kwargs['email'].startswith('attack-plane-throwaway-')
    factory.side_effect = plane.transport.AuthenticationError('Invalid login')
    with pytest.raises(plane.transport.AuthenticationError):
        plane._throwaway(admin)


def test_path_fill_is_route_scoped_and_escapes_slashes():
    path = '/api/v1/chats/{id}'
    assert plane._fill(path, {(path, 'id'): 'a/b?c#d'}) == '/api/v1/chats/a%2Fb%3Fc%23d'
    with pytest.raises(KeyError):
        plane._fill(path, {('/api/v1/knowledge/{id}', 'id'): 'wrong-resource'})


def test_unseedable_is_reported_without_http_or_fabricated_status():
    route = 'DELETE /api/v1/auths/oauth/sessions/{provider}'
    client = fake_client()
    assert plane.drive_every_route(client, {}, spec=tiny_spec([route])) == {}
    client.request.assert_not_called()
    assert plane.unentered_routes('drive') == {route: None}
    assert (
        plane._PASSES['drive'].skipped[route] == seeds.parameter_for(route.split(' ', 1)[1], 'provider')['unseedable']
    )
    assert plane._PASSES['drive'].statuses == {}


def test_transport_failure_flushes_only_completed_responses():
    client = fake_client()
    client.request.side_effect = [response(200), requests.ConnectionError('stack down')]
    with pytest.raises(requests.ConnectionError):
        plane.drive_every_route(client, {}, spec=tiny_spec(['GET /a', 'GET /b']))
    data = json.loads(hits_path().read_text())
    assert data['hits'] == ['GET /a']
    assert data['passes']['drive']['statuses'] == {'GET /a': {'200': 1}}
    assert data['passes']['drive']['unentered'] == {'GET /b': None}


def test_the_artefact_carries_what_the_gate_needs_to_tell_a_miss_apart():
    # A route the gate finds uncovered could have been never driven, driven
    # without a response, or driven with its configuration guard lost. Those
    # need different answers, so the artefact has to keep them apart.
    client = Mock(spec=plane.transport.AttackClient)
    client.request.side_effect = requests.exceptions.ReadTimeout('Read timed out. (read timeout=60)')
    plane._drive_response(client, 'POST /silent', '/silent', 'drive')
    plane._PASSES['drive'].config_unverified['POST /guarded'] = 'snapshot lost'
    plane.flush_hits()
    persisted = json.loads(hits_path().read_text())['passes']['drive']
    assert 'POST /silent' in persisted['unanswered']
    assert 'POST /guarded' in persisted['config_unverified']


def test_repeated_pass_does_not_inherit_old_entries():
    spec = tiny_spec(['GET /item'])
    plane.drive_every_route(fake_client(), {}, spec=spec)
    plane.drive_every_route(fake_client(404), {}, spec=spec)
    assert plane.unentered_routes('drive') == {'GET /item': 404}
    assert json.loads(hits_path().read_text())['hits'] == []


def test_drive_uses_returned_status_for_crashes_and_html_reflection():
    client = fake_client()
    html = response(500, plane.REFLECTION_PROBE)
    html.headers['Content-Type'] = 'text/html; charset=utf-8'
    client.request.side_effect = [html]
    outcomes = plane.drive_every_route(client, {}, spec=tiny_spec(['GET /item']))
    assert outcomes['GET /item'].status == 500
    assert outcomes['GET /item'].entered
    assert outcomes['GET /item'].reflected
    assert plane._PASSES['drive'].crashes == {'GET /item': html.text}


def test_child_deletes_precede_parents_and_bulk_deletes_are_last():
    child = 'DELETE /api/v1/chats/{id}/messages/{message_id}'
    parent = 'DELETE /api/v1/chats/{id}'
    bulk = 'DELETE /api/v1/chats/'
    assert sorted([bulk, parent, child], key=plane._read_before_destroy) == [child, parent, bulk]
    assert 'DELETE /api/v1/files/all' not in plane.operations()


def timing_out_client():
    client = Mock(spec=plane.transport.AttackClient)
    client.request.side_effect = requests.exceptions.ReadTimeout('Read timed out. (read timeout=60)')
    return client


def test_a_route_that_never_answers_is_measured_rather_than_ending_the_pass():
    # A hosted runner is slower than a laptop, so a route that merely takes too
    # long must not abort the pass: everything after it would go undriven while
    # the job still reported a result. The route is recorded, never entered.
    outcome = plane._drive_response(timing_out_client(), 'POST /slow', '/slow', 'drive')
    assert outcome.timed_out and not outcome.entered
    tally = plane._PASSES['drive']
    assert 'POST /slow' in tally.expected
    assert 'POST /slow' in tally.unanswered
    assert 'POST /slow' not in tally.entered
    assert 'POST /slow' not in tally.accepted
    assert 'POST /slow' not in tally.statuses


def test_a_dropped_connection_on_a_driven_route_stays_fatal():
    # The opposite of a timeout, deliberately. The client has already spent its
    # retry budget on the drop; a write may have committed unseen, and a stack
    # that has gone away is not something to keep driving hundreds of routes
    # over while reporting them as merely unanswered.
    client = Mock(spec=plane.transport.AttackClient)
    client.request.side_effect = requests.exceptions.ConnectionError('Connection aborted, RemoteDisconnected')
    with pytest.raises(requests.exceptions.ConnectionError):
        plane._drive_response(client, 'POST /silent', '/silent', 'drive')


def test_a_configuration_guard_that_loses_its_connection_leaves_the_pass_unverified(monkeypatch):
    # The guard is the exception: losing its snapshot is losing evidence, and
    # ending the pass there would lose every route after it as well. CI drops
    # this connection where a workstation merely runs slow.
    monkeypatch.setattr(plane, 'preserve_configuration', configuration.preserve_configuration)
    monkeypatch.setattr(
        configuration,
        'snapshot',
        Mock(side_effect=requests.exceptions.ConnectionError('Connection aborted, RemoteDisconnected')),
    )
    client = fake_client()
    tally = plane.seed_every_writable_field(client, {}, spec=tiny_spec(['POST /item']), payloads=['hostile'])
    assert client.request.called, 'the pass stopped instead of driving the route unguarded'
    assert 'POST /item' in tally.config_unverified
    assert not tally.config_restore_verified


def test_a_timed_out_route_is_never_counted_as_covered():
    plane._drive_response(timing_out_client(), 'POST /slow', '/slow', 'drive')
    assert 'POST /slow' in plane.unentered_routes('drive')
    assert 'POST /slow' in plane.unentered_routes()


def test_a_timed_out_route_is_reported_by_the_reach_control():
    # The reach control requires every expected route to be accounted for. A
    # timeout is a third outcome beside a status and an unseedable skip.
    plane._drive_response(timing_out_client(), 'POST /slow', '/slow', 'seeding')
    tally = plane._PASSES['seeding']
    assert tally.statuses.keys() | tally.skipped.keys() | tally.unanswered.keys() == tally.expected


def test_a_timed_out_seed_does_not_spend_the_rest_of_its_payload_batches():
    client = timing_out_client()
    plane._seed_route(client, 'POST /slow', '/slow', ['a', 'b'], ('payload',), False)
    # One request per batch, not the follow-up single-field and leave-one-out
    # drives: they would each pay the full timeout for no new measurement.
    assert client.request.call_count == 1


def test_a_configuration_guard_that_times_out_leaves_the_pass_unverified(monkeypatch):
    # The guard is instrumentation, not a measurement. Losing it for one route
    # must not end the pass, and must not let the pass claim it verified config:
    # config_restore_verified is what later readers trust, so it has to mean
    # "checked", never "attempted".
    monkeypatch.setattr(plane, 'preserve_configuration', configuration.preserve_configuration)
    monkeypatch.setattr(
        configuration,
        'snapshot',
        Mock(side_effect=requests.exceptions.ReadTimeout('Read timed out. (read timeout=300)')),
    )
    client = fake_client()
    tally = plane.seed_every_writable_field(client, {}, spec=tiny_spec(['POST /item']), payloads=['hostile'])
    assert client.request.called, 'the pass stopped instead of driving the route unguarded'
    assert 'POST /item' in tally.config_unverified
    assert not tally.config_restore_verified


def test_a_pass_whose_guards_all_held_still_claims_verification(monkeypatch, tmp_path):
    # The negative control for the above: without it, always-False would pass
    # and the assertion would prove nothing.
    monkeypatch.setenv('ATTACK_CONFIG_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(plane, 'preserve_configuration', configuration.preserve_configuration)
    monkeypatch.setattr(configuration, 'snapshot', Mock(return_value={}))
    monkeypatch.setattr(configuration, 'restore', Mock())
    client = fake_client()
    client.base_url = 'http://offline'
    tally = plane.seed_every_writable_field(client, {}, spec=tiny_spec(['POST /item']), payloads=['hostile'])
    assert not tally.config_unverified
    assert tally.config_restore_verified


def test_the_5xx_report_is_the_gate_message_itself_not_pytest_explanation():
    # This control used to read str(AssertionError), which embeds pytest's own
    # repr of the tally -- so it passed under -q and failed under -v, which is
    # what CI runs. Assert on the report the gate builds.
    tally = plane.Seeding()
    plane.record('POST /broken', 422, 'Earlier validation refusal', pass_name='seeding')
    report = plane.crash_report(tally)
    assert report == ''
    tally.crashes['POST /broken'] = 'boom'
    tally.statuses['POST /broken'] = {422: 1, 500: 1}
    assert '500' in plane.crash_report(tally)
    assert '422' not in plane.crash_report(tally)


@pytest.mark.parametrize('pass_name', ['seeding', 'drive'])
def test_5xx_gate_message_includes_every_route_status_and_actionable_body(pass_name):
    from .test_live_plane import test_live_drive_has_its_own_5xx_assertion, test_live_seeding_has_its_own_5xx_assertion

    bodies = {
        'POST /broken': 'x' * 450 + ' model_type: expected a dictionary',
        'DELETE /proxy/{server_id}/{path}': '<html>Unsupported method DELETE</html>',
        'GET /empty-error': '',
    }
    outcomes = {}
    for route, status in zip(bodies, [500, 501, 503], strict=True):
        plane.record(route, 422, 'Earlier validation refusal', pass_name=pass_name)
        result = response(status)
        result._content = bodies[route].encode()
        client = fake_client()
        client.request.side_effect = [result]
        outcomes[route] = plane._drive_response(client, route, route.split(' ', 1)[1], pass_name)
        # A later success must not clear the seeding failure or hide its status.
        plane.record(route, 200, 'Later success', pass_name=pass_name)
    with pytest.raises(AssertionError):
        if pass_name == 'seeding':
            test_live_seeding_has_its_own_5xx_assertion(plane._PASSES[pass_name])
        else:
            test_live_drive_has_its_own_5xx_assertion(outcomes)
    # The gate's own message, not pytest's explanation of the failed assert:
    # that explanation embeds a repr of the tally, so reading it back asserted
    # something else entirely and flipped with -q/-v.
    message = plane.crash_report(plane._PASSES[pass_name]) if pass_name == 'seeding' else plane.drive_report(outcomes)
    for route, status in zip(bodies, [500, 501, 503], strict=True):
        assert route in message
        assert str(status) in message
        assert repr(bodies[route]) in message
    assert '422' not in message
    assert 'Earlier validation refusal' not in message
    assert 'Later success' not in message


def test_the_skeleton_carries_what_no_string_derivation_can_report():
    # The 50-route failure in one case: `enabled` and `count` are required and
    # are not strings, so a body built from writable fields alone is refused
    # before the handler and the route is driven without ever being entered.
    skeleton = {'enabled': False, 'count': 0}
    assert plane._body_for(['name'], 'hostile', skeleton) == {
        'enabled': False,
        'count': 0,
        'name': 'hostile',
    }


def test_planting_never_writes_through_to_the_skeleton_it_was_given():
    skeleton = {'items': [{'kind': 'page'}]}
    plane._body_for(['items[].label'], 'hostile', skeleton)
    assert skeleton == {'items': [{'kind': 'page'}]}


def test_an_empty_skeleton_list_is_planted_into_rather_than_indexed():
    # A skeleton's `[]` is a list, so the pre-skeleton `_plant` would index
    # [0] into it and raise instead of planting.
    assert plane._body_for(['tags[]'], 'hostile', {'tags': []}) == {'tags': ['hostile']}


def test_a_body_with_no_skeleton_is_built_exactly_as_before():
    assert plane._body_for(['a.b'], 'hostile') == {'a': {'b': 'hostile'}}


@pytest.mark.parametrize(
    ('detail', 'expected'),
    [
        ([{'loc': ['body', 'rrule'], 'type': 'value_error'}], {'rrule'}),
        ([{'loc': ['body', 'items', 0, 'type']}], {'items[].type'}),
        ([{'loc': ['body', 'a']}, {'loc': ['body', 'b']}], {'a', 'b'}),
        ([{'loc': ['body']}], set()),
        ([{'loc': []}], set()),
        ('not a list', set()),
        (None, set()),
    ],
)
def test_rejected_fields_are_read_in_the_derivation_s_own_spelling(detail, expected):
    assert plane._rejected_fields({'detail': detail} if detail is not None else {}) == expected
    assert plane._rejected_fields(None) == set()


def test_a_constrained_field_keeps_its_skeleton_value_but_is_still_driven_alone():
    client = fake_client(200)
    plane._seed_route(
        client,
        'POST /item',
        '/item',
        ['kind', 'label'],
        ['hostile'],
        False,
        skeleton={'kind': 'page'},
        constrained=('kind',),
    )
    bodies = [call.kwargs['json'] for call in client.request.call_args_list]
    # All-fields body leaves `kind` alone so the route is entered at all; the
    # payload for `kind` is still driven, where its refusal is the measurement.
    assert bodies[0] == {'kind': 'page', 'label': 'hostile'}
    assert {'kind': 'hostile'} in bodies
    # Leave-one-out omits only what the all-fields body actually planted:
    # dropping a field it never carried would repeat a request already sent.
    # It carries no skeleton either, per COVERAGE-001.
    assert bodies[-1] == {}


def test_a_refused_field_is_reverted_once_and_the_refusal_is_still_recorded():
    client = Mock()
    client.base_url = 'http://stack'
    client.request.side_effect = [
        response(422, {'detail': [{'loc': ['body', 'rrule'], 'type': 'value_error'}]}),
        *[response(200) for _ in range(10)],
    ]
    plane._seed_route(
        client,
        'POST /item',
        '/item',
        ['rrule', 'title'],
        ['hostile'],
        False,
        skeleton={'start': 0},
    )
    bodies = [call.kwargs['json'] for call in client.request.call_args_list]
    assert bodies[0] == {'start': 0, 'rrule': 'hostile', 'title': 'hostile'}
    # The retry drops exactly the field the response named, and nothing else.
    assert bodies[1] == {'start': 0, 'title': 'hostile'}
    # And the original refusal still drives every field individually, so the
    # payload that was refused stays in the measurement.
    assert {'rrule': 'hostile'} in bodies


def test_a_response_that_names_no_field_costs_no_extra_request():
    client = fake_client(500)
    plane._seed_route(client, 'POST /item', '/item', ['a'], ['hostile'], False, skeleton={})
    # All-fields, then leave-one-out. A 500 names no field, so nothing is
    # reverted and no request is spent guessing which one it might have been.
    assert [call.kwargs['json'] for call in client.request.call_args_list] == [{'a': 'hostile'}, {}]


def test_a_route_the_response_refuses_wholesale_is_not_retried_with_the_same_body():
    # Every plantable field refused: `kept` equals `plantable` minus all of
    # them, so a retry would send the skeleton the drive pass already sends.
    client = Mock()
    client.base_url = 'http://stack'
    client.request.side_effect = [
        response(422, {'detail': [{'loc': ['body', 'a']}]}),
        *[response(200) for _ in range(5)],
    ]
    plane._seed_route(client, 'POST /item', '/item', ['a'], ['hostile'], False, skeleton={'x': 0})
    bodies = [call.kwargs['json'] for call in client.request.call_args_list]
    assert bodies == [{'x': 0, 'a': 'hostile'}, {}]


def test_the_drive_pass_sends_the_body_the_schema_requires():
    # A route with no writable string fields is one the seeding pass never
    # seeds, so this pass is the only one that can reach it -- and without a
    # body it answers 422 to the request meant to cover it.
    client = fake_client(200)
    spec = {
        'paths': {
            '/item': {
                'post': {
                    'requestBody': {
                        'content': {
                            'application/json': {
                                'schema': {
                                    'type': 'object',
                                    'required': ['count'],
                                    'properties': {'count': {'type': 'integer'}},
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    plane.drive_every_route(client, {}, spec=spec)
    assert client.request.call_args_list[0].kwargs['json'] == {'count': 0}


def test_the_drive_pass_sends_no_body_where_the_route_declares_none():
    client = fake_client(200)
    plane.drive_every_route(client, {}, spec={'paths': {'/item': {'get': {}}}})
    assert 'json' not in client.request.call_args_list[0].kwargs


def test_every_route_with_a_json_body_in_the_committed_spec_has_a_skeleton():
    # The gap this closes is measured against the real document, not a fixture.
    skeletons = plane.body_skeletons(seeds.SPEC)
    writable = plane.writable_string_fields(seeds.SPEC)
    assert set(writable) <= set(skeletons)
    assert len(skeletons) >= len(writable)


def test_only_the_all_fields_body_rides_the_skeleton():
    # COVERAGE-001. The skeleton fills required fields the body is not
    # targeting, which is inert for a name and destructive for a field that
    # configures a subsystem: a single-field probe of one key on a route that
    # replaces a whole configuration section blanks every other required key,
    # and the application does exactly what it was told. The all-fields body is
    # what earns coverage, so it keeps the skeleton; the probes that exist to
    # catch a sibling field vetoing a write go back to carrying only what they
    # are probing, which is what they carried before the skeleton existed.
    client = fake_client(400)
    plane._seed_route(
        client,
        'POST /item',
        '/item',
        ['a', 'b'],
        ['hostile'],
        False,
        skeleton={'engine': '', 'model': ''},
    )
    bodies = [call.kwargs['json'] for call in client.request.call_args_list]
    assert bodies[0] == {'engine': '', 'model': '', 'a': 'hostile', 'b': 'hostile'}
    assert {'engine': '', 'model': ''} not in bodies
    for body in bodies[1:]:
        assert set(body) <= {'a', 'b'}, body


def test_the_drive_pass_sends_a_body_only_where_seeding_sends_none():
    # The other half of COVERAGE-001. The drive pass's body IS the skeleton, so
    # on a route that replaces a configuration section it blanks every required
    # field at once -- which is how `retrieval/embedding/update` lost the
    # embedding engine and model after the seeding pass had been made safe.
    # Drive exists to reach routes nothing else reaches, and coverage is the
    # union across passes, so a route the seeding pass already enters needs no
    # body here and gets none.
    spec = tiny_spec(['POST /seeded'])
    spec['paths']['/unseeded'] = {
        'post': {
            'requestBody': {
                'content': {
                    'application/json': {
                        'schema': {
                            'type': 'object',
                            'required': ['enabled'],
                            'properties': {'enabled': {'type': 'boolean'}},
                        }
                    }
                }
            }
        }
    }
    client = fake_client(200)
    plane.drive_every_route(client, {}, spec=spec)
    sent = {call.args[1]: call.kwargs.get('json', '<no body>') for call in client.request.call_args_list}
    assert sent['/seeded'] == '<no body>'
    assert sent['/unseeded'] == {'enabled': False}


def test_seeding_holds_a_declared_id_in_the_all_fields_body_and_still_probes_it_alone():
    client = fake_client(201)
    parameters = seeds.Resolved(fields={'POST /item': {'json': {'a': 'real-id'}}})
    plane.seed_every_writable_field(client, parameters, spec=tiny_spec(['POST /item']), payloads=['hostile'])
    bodies = [call.kwargs['json'] for call in client.request.call_args_list]
    assert bodies[0] == {'a': 'real-id', 'b': 'hostile', 'c': 'hostile'}
    assert {'a': 'hostile'} in bodies  # the id field is still attacked, alone
    assert not any(body.get('a') == 'hostile' and len(body) > 1 for body in bodies)


def test_a_field_on_a_declared_path_is_held_not_planted_over_it():
    # `image[]` planted after a declared `image` turns the id into a list of payloads.
    assert plane._overlaps('image[]', 'image')
    assert plane._overlaps('image', 'image[]')
    assert plane._overlaps('files[].id', 'files[].id')
    assert not plane._overlaps('files[].filename', 'files[].id')
    assert not plane._overlaps('collection_name', 'collection_names[]')


def test_the_drive_pass_sends_declared_query_parameters():
    client = fake_client(200)
    parameters = seeds.Resolved(fields={'GET /item': {'params': {'id': 'real-id'}}})
    plane.drive_every_route(client, parameters, spec={'paths': {'/item': {'get': {}}}})
    kwargs = client.request.call_args_list[0].kwargs
    assert kwargs['params'] == {'id': 'real-id'}
    assert 'json' not in kwargs


def test_the_drive_pass_sends_declared_multipart_parts_and_no_json():
    client = fake_client(200)
    parts = [('file', ('attack.py', '# attack', 'text/x-python'))]
    parameters = seeds.Resolved(fields={'POST /upload': {'files': parts, 'form': {'urlIdx': '0'}}})
    plane.drive_every_route(client, parameters, spec={'paths': {'/upload': {'post': {}}}})
    kwargs = client.request.call_args_list[0].kwargs
    assert kwargs['files'] == parts
    assert kwargs['data'] == {'urlIdx': '0'}
    assert 'json' not in kwargs


def test_the_drive_pass_sends_declared_json_alone_on_a_seeded_route():
    # `knowledge/{id}/file/move`: seeding probes every field with a payload, so no
    # pass sent the real file id with a null directory, and drive sent no body.
    # Only the declared ids go -- never the skeleton, which is COVERAGE-001.
    client = fake_client(200)
    parameters = seeds.Resolved(fields={'POST /seeded': {'json': {'a': 'real-id'}}})
    plane.drive_every_route(client, parameters, spec=tiny_spec(['POST /seeded']))
    assert client.request.call_args_list[0].kwargs['json'] == {'a': 'real-id'}


def test_image_prompt_drive_sends_the_body_before_checking_the_v2_refusal(monkeypatch):
    from . import crossuser

    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    path = '/api/v1/tasks/image_prompt/completions'
    route = f'POST {path}'
    entry = {
        'route': route,
        'json': {'model': '{model}', 'messages': [{'role': 'user', 'content': 'Fictional image prompt control'}]},
    }
    context = seeds.SeedContext(None, None, seeds.SURFACE)
    context.values['model'] = 'fictional-model'
    parameters = seeds.Resolved(fields=seeds.resolve_fields(context, entries=[entry]))
    client = Mock(spec=plane.transport.AttackClient)
    client.request.side_effect = lambda *args, **kwargs: response(404, {'detail': 'Not Found'})

    spec = tiny_spec([route], ['model'])
    outcome = plane.drive_every_route(client, parameters, spec=spec)[route]

    client.request.assert_called_once_with(
        'POST',
        path,
        json={'model': 'fictional-model', 'messages': [{'role': 'user', 'content': 'Fictional image prompt control'}]},
    )
    declaration = {'status': 404, 'detail': 'Not Found', 'json': {'detail': 'Not Found'}}
    assert route not in plane.operations()
    assert declaration['status'] == 404
    assert crossuser.refused_as_expected(declaration, outcome.status, outcome.body)
    assert not crossuser.refused_as_expected(declaration, 422, '{"detail":"body missing"}')


@pytest.mark.parametrize(
    'status,body,unavailable',
    [
        (503, {'detail': {'code': 'soev_not_configured'}}, True),
        (500, {'detail': {'code': 'soev_not_configured'}}, False),
        (502, {'detail': {'code': 'soev_not_configured'}}, False),
        (503, {'detail': {'code': 'provider_throttled'}}, False),
        (503, {'detail': 'soev_not_configured'}, False),
        (503, {'code': 'soev_not_configured'}, False),
        (503, 'soev_not_configured', False),
        (503, {'detail': {'code': 'soev_not_configured', 'detail': 'x' * 3000}}, True),
    ],
)
def test_only_exact_soev_unconfigured_response_is_driven_without_a_crash(status, body, unavailable, monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'waive')
    client = Mock()
    client.request.return_value = response(status, body)
    outcome = plane._drive_response(client, 'GET /local', '/local', 'drive')
    assert outcome.entered
    assert outcome.unavailable is unavailable
    assert outcome.crashed is (not unavailable)
    assert bool(plane._PASSES['drive'].crashes) is (not unavailable)
    assert bool(plane.drive_report({'GET /local': outcome})) is (not unavailable)


def test_soev_unconfigured_is_a_crash_in_drive_mode(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    client = Mock()
    client.request.return_value = response(503, {'detail': {'code': 'soev_not_configured'}})
    outcome = plane._drive_response(client, 'GET /local', '/local', 'drive')
    assert outcome.crashed


def test_personal_server_list_is_a_bodyless_platform_read(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    path = '/api/v1/cloud-sync/mcp-servers'
    route = f'GET {path}'
    client = fake_client()
    spec = {'paths': {path: {'get': seeds.SPEC['paths'][path]['get']}}}
    assert 'requestBody' not in spec['paths'][path]['get'] and 'parameters' not in spec['paths'][path]['get']
    assert route in seeds.ordinary_targets() and route not in seeds.DESTRUCTIVE
    assert route in seeds.SOEV_BACKED
    outcomes = plane.drive_every_route(client, {}, spec=spec)
    client.request.assert_called_once_with('GET', path)
    assert outcomes[route].entered


def test_the_connection_control_stays_a_provider_connection_without_a_server():
    """The schema's first provider drives the owner control; a personal server's id is optional, so none is sent."""
    from .benign_requests import benign_request

    assert benign_request('POST /api/v1/cloud-sync/connections', {}) == {'json': {'provider': 'onedrive'}}


def test_conversation_versions_is_a_platform_owner_read(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    path = '/api/v1/threads/{thread_id}/versions'
    route = f'GET {path}'
    client = fake_client()
    spec = {'paths': {path: {'get': seeds.SPEC['paths'][path]['get']}}}
    assert route in seeds.ordinary_targets() and route not in seeds.DESTRUCTIVE
    assert route in seeds.SOEV_BACKED
    outcomes = plane.drive_every_route(client, {(path, 'thread_id'): 'owner-thread'}, spec=spec)
    client.request.assert_called_once_with('GET', '/api/v1/threads/owner-thread/versions')
    assert outcomes[route].entered


def test_thread_object_download_is_a_platform_owner_read(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    path = '/api/v1/threads/{thread_id}/objects/{object_id}'
    route = f'GET {path}'
    client = fake_client()
    spec = {'paths': {path: {'get': seeds.SPEC['paths'][path]['get']}}}
    assert route in seeds.ordinary_targets() and route not in seeds.DESTRUCTIVE
    assert route in seeds.SOEV_BACKED
    object_id = 'b' * 32
    parameters = {(path, 'thread_id'): 'owner-thread', (path, 'object_id'): object_id}
    outcomes = plane.drive_every_route(client, parameters, spec=spec)
    client.request.assert_called_once_with('GET', f'/api/v1/threads/owner-thread/objects/{object_id}')
    assert outcomes[route].entered
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'waive')
    assert seeds.route_waived(route)


def test_conversation_mark_read_is_driven_as_a_bodyless_write(monkeypatch):
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    path = '/api/v1/threads/{thread_id}/read'
    route = f'POST {path}'
    client = fake_client()
    spec = {'paths': {path: {'post': seeds.SPEC['paths'][path]['post']}}}
    declaration = next(entry for entry in seeds.SURFACE['field'] if entry['route'] == route)
    fields = seeds.resolve_fields(seeds.SeedContext(client, client, seeds.SURFACE), entries=[declaration])
    parameters = seeds.Resolved({(path, 'thread_id'): 'owner-thread'}, fields=fields)
    assert plane._read_before_destroy(route)[0] == 1
    assert route in seeds.ordinary_targets() and route not in seeds.DESTRUCTIVE
    assert not seeds.route_waived(route)
    outcomes = plane.drive_every_route(client, parameters, spec=spec)
    client.request.assert_called_once_with(
        'POST', '/api/v1/threads/owner-thread/read', headers={'Content-Type': 'application/json'}
    )
    assert outcomes[route].entered


def test_fanout_queries_extend_existing_reads_without_adding_routes():
    assert len(plane.operations()) == 296
    for path, name in [
        ('/api/v1/chats/', 'include_sidebar'),
        ('/api/v1/chats/list', 'include_sidebar'),
        ('/api/v1/chats/{id}', 'include_versions'),
        ('/api/v1/knowledge/{id}/files', 'include_context'),
    ]:
        parameters = seeds.SPEC['paths'][path]['get']['parameters']
        parameter = next(item for item in parameters if item['name'] == name)
        assert parameter['in'] == 'query' and parameter['schema']['type'] == 'boolean'
        assert parameter['schema']['default'] is False


def test_changed_file_routes_keep_the_same_plane_and_no_exemption():
    routes = set(plane.operations())
    assert len(routes) == 296
    assert {
        'POST /api/v1/files/',
        'GET /api/v1/files/{id}/content',
        'HEAD /api/v1/files/{id}/content',
        'GET /api/v1/files/{id}/content/{file_name}',
    } <= routes
    assert not any(
        seeds.route_waived(route)
        for route in routes
        if route
        in {'POST /api/v1/files/', 'GET /api/v1/files/{id}/content', 'GET /api/v1/files/{id}/content/{file_name}'}
    )


def test_original_recovery_and_edit_refusal_do_not_remove_operations():
    routes = set(plane.operations())
    assert len(routes) == 296
    assert {
        'POST /api/v1/files/{id}/data/content/update',
        'GET /api/v1/files/{id}/content',
    } <= routes


def test_question_answer_is_driven_as_a_no_in_private_mode(monkeypatch):
    """[Claude] GRA-892: the sweep's answer is a no to the seeded message, so no call can run."""
    monkeypatch.setenv('RUNTIME_SOEV_BACKED', 'drive')
    path = '/api/v1/chats/{id}/messages/{message_id}/answer'
    route = f'POST {path}'
    assert route in seeds.ordinary_targets() and route not in seeds.DESTRUCTIVE
    assert route in seeds.SOEV_BACKED
    client = fake_client()
    spec = {'paths': {path: {'post': seeds.SPEC['paths'][path]['post']}}, 'components': seeds.SPEC['components']}
    (field,) = [item for item in seeds.SURFACE['field'] if item['route'] == route]
    parameters = seeds.Resolved(fields={route: {'json': field['json']}})
    parameters.update({(path, 'id'): 'owned-chat', (path, 'message_id'): 'owned-message'})
    outcomes = plane.drive_every_route(client, parameters, spec=spec)
    method, target = client.request.call_args.args
    assert (method, target) == ('POST', '/api/v1/chats/owned-chat/messages/owned-message/answer')
    assert client.request.call_args.kwargs['json'] == {'answering': 'root:1', 'approve': False}
    assert outcomes[route].entered
