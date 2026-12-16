"""HTTP contracts for the subject-scoped cloud-sync router and popup page."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from open_webui.routers import cloud_sync
from open_webui.soev.client import SoevClient, close_client


@pytest.fixture
def api(monkeypatch, platform_capabilities):
    """Exercise the real client against queued HTTP responses without network access."""
    monkeypatch.setattr('open_webui.config.SOEV_API_URL', 'https://soev.invalid')
    requests, responses = [], []
    refs = []

    async def login_token(ref):
        refs.append(ref)
        return 'fictional-alice-token'

    monkeypatch.setattr('open_webui.soev.client.user_token', login_token)

    def handle(request):
        requests.append(request)
        return responses.pop(0)

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        'open_webui.soev.client.httpx.AsyncClient',
        lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    client = SoevClient('https://soev.invalid', 'invalid-test-runtime-key')
    monkeypatch.setattr(cloud_sync.identity, 'build_client', Mock(return_value=client))
    link = AsyncMock()
    app = FastAPI()
    app.include_router(cloud_sync.router, prefix='/api/v1/cloud-sync')
    user = SimpleNamespace(id='alice', role='user', email='alice@example.com')
    app.dependency_overrides[cloud_sync.get_verified_user] = lambda: user
    with TestClient(app) as browser:
        browser.portal.call(close_client)
        yield SimpleNamespace(browser=browser, app=app, requests=requests, responses=responses, refs=refs, link=link)
        browser.portal.call(close_client)
    assert not responses


def response(body, status=200):
    return httpx.Response(status, json=body)


@pytest.mark.parametrize('provider', ['onedrive', 'google_drive'])
def test_create_connection_returns_the_authorize_url(api, provider):
    """Creating a subject connection starts consent through a separate asserted call."""
    api.responses.extend(
        [
            response({'id': 'connection-1', 'lifecycle': 'pending'}, 201),
            response({'authorize_url': 'https://provider.invalid/consent', 'expires_at': '2026-09-17T12:00:00Z'}),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': provider})
    assert result.status_code == 200
    assert result.json() == {'connection_id': 'connection-1', 'authorize_url': 'https://provider.invalid/consent'}
    assert json.loads(api.requests[0].content) == {'source_kind': provider, 'credential_kind': 'user_oauth'}
    if provider == 'google_drive':
        assert json.loads(api.requests[1].content) == {'owner_email': 'alice@example.com'}
    else:
        assert not api.requests[1].content
    assert [(request.method, request.url.path) for request in api.requests] == [
        ('POST', '/v1/connections'),
        ('POST', '/v1/connections/connection-1/authorize'),
    ]
    assert api.refs == ['owui:user:alice', 'owui:user:alice']
    assert_login_headers(api.requests)


def test_create_connection_reuses_an_existing_healthy_connection_without_consent(api):
    """soev-api answers with the user's enabled connection: no authorize call, no authorize URL."""
    api.responses.append(response({'id': 'conn-live', 'source_kind': 'onedrive', 'lifecycle': 'enabled'}))
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': 'onedrive'})
    assert result.status_code == 200
    assert result.json() == {'connection_id': 'conn-live', 'authorize_url': None}
    assert [(request.method, request.url.path) for request in api.requests] == [('POST', '/v1/connections')]
    assert_login_headers(api.requests)


@pytest.mark.parametrize(
    'connection',
    [
        {'lifecycle': 'pending'},
        {'lifecycle': 'suspended:reauth'},
        {'lifecycle': 'enabled', 'last_error': 'reauth_required'},
    ],
)
def test_create_connection_authorizes_an_existing_connection_that_needs_consent(api, connection):
    """A returned pending, suspended or failing connection gets consent instead of a duplicate."""
    api.responses.extend(
        [
            response({'id': 'conn-old', 'source_kind': 'onedrive', **connection}),
            response({'authorize_url': 'https://provider.invalid/consent'}),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': 'onedrive'})
    assert result.status_code == 200
    assert result.json() == {'connection_id': 'conn-old', 'authorize_url': 'https://provider.invalid/consent'}
    assert [(request.method, request.url.path) for request in api.requests] == [
        ('POST', '/v1/connections'),
        ('POST', '/v1/connections/conn-old/authorize'),
    ]


@pytest.mark.parametrize('result', ['pending', 'error', 'invalid'])
def test_the_done_page_posts_the_result_and_closes(api, result, monkeypatch):
    """The popup posts its escaped result to its own origin and each configured product origin, then closes."""
    monkeypatch.setattr(cloud_sync, 'CORS_ALLOW_ORIGIN', ['*', 'http://localhost:18273', '</script>'])
    connection = '</script><script>alert(1)</script>'
    page = api.browser.get('/api/v1/cloud-sync/connect/done', params={'connection': connection, 'result': result})
    assert page.status_code == 200
    assert page.headers['cache-control'] == 'no-store'
    assert 'window.close();' in page.text
    assert page.text.count('</script>') == 1
    origins = page.text.split('new Set([window.location.origin, ...', 1)[1].split('])', 1)[0]
    assert json.loads(origins) == ['</script>', 'http://localhost:18273']
    payload = page.text.split('postMessage(', 1)[1].split(', origin)', 1)[0]
    assert json.loads(payload) == {'type': 'soev_connect', 'connection': connection, 'result': result}
    assert not api.requests
    # The hostile value reaches the page only JSON-encoded inside the one script, never as markup.
    assert connection not in page.text
    assert page.text.count('<script>') == 1
    assert 'alert(1)' not in page.text.split('</script>', 1)[1]
    # The message goes out at once; only closing waits for the user to see the result.
    assert page.text.index('postMessage(') < page.text.index('setTimeout(') < page.text.index('window.close();')
    assert 'http' not in page.text.split('</script>', 1)[1]


@pytest.mark.parametrize(
    ('result', 'language', 'title', 'line'),
    [
        ('pending', 'en-US,en;q=0.9', 'Connected.', 'This window closes by itself.'),
        ('pending', 'nl-NL,nl;q=0.9,en;q=0.8', 'Verbonden.', 'Dit venster sluit vanzelf.'),
        ('error', 'en', 'Could not connect.', 'You can close this window.'),
        ('invalid', 'nl', 'Verbinden is niet gelukt.', 'Je kunt dit venster sluiten.'),
        ('interaction_required', 'en-GB', 'One more step…', 'The sign-in page opens in a moment.'),
        ('interaction_required', 'nl-BE', 'Nog één stap…', 'De aanmeldpagina opent zo.'),
        ('error', 'de-DE', 'Could not connect.', 'You can close this window.'),
    ],
)
def test_the_done_page_shows_the_result_in_the_readers_language(api, result, language, title, line):
    page = api.browser.get(
        '/api/v1/cloud-sync/connect/done',
        params={'connection': 'c', 'result': result},
        headers={'Accept-Language': language},
    )
    assert page.status_code == 200
    assert f'<title>{title}</title>' in page.text
    assert f'<h1>{title}</h1><p>{line}</p>' in page.text
    assert f'<html lang="{"nl" if language.startswith("nl") else "en"}">' in page.text
    assert 'prefers-color-scheme:dark' in page.text
    assert 'prefers-reduced-motion:reduce' in page.text


@pytest.mark.parametrize('cadence', [None, 60])
def test_a_schedule_is_registered_on_the_kbs_collection_key(api, cadence):
    """Registration derives the destination from the KB route and rejects a body override."""
    body = {
        'connection_id': 'connection-1',
        'kind': 'content',
        'scope': {'drive_id': 'drive', 'item_id': 'folder'},
    }
    if cadence is not None:
        body['cadence_minutes'] = cadence
    api.responses.append(
        response({'id': 'schedule-1', **body, 'collection_key': 'corpus:drive', 'subscribers': ['kb-1']}, 201)
    )
    result = api.browser.post('/api/v1/cloud-sync/knowledge/kb-1/schedules', json=body)
    assert result.status_code == 200
    assert json.loads(api.requests[0].content) == {**body, 'collection_key': 'kb-1'}
    assert api.requests[0].url.path == '/v1/schedules'
    assert_login_headers(api.requests)
    assert (
        api.browser.post(
            '/api/v1/cloud-sync/knowledge/kb-1/schedules', json={**body, 'collection_key': 'foreign'}
        ).status_code
        == 422
    )


def test_sync_status_shapes_the_schedule_and_the_connection(api):
    """Status includes run progress, due time, expiry and connection lifecycle across pages.

    Catalog pages are bundled, followed by one authorized connection bundle:
    three calls here including the second schedule page. The
    `last_run` below is a verbatim soev-api StoredRun — there is no `status`
    field; the fork derives one with `runStatus()`.
    """
    detail = {
        'id': 'schedule-1',
        'connection_id': 'connection-1',
        'collection_key': 'corpus:drive',
        'subscribers': ['kb-1', 'kb-2'],
        'subscriber_count': 2,
        'document_count': 12,
        'source_kind': 'onedrive',
        'last_run': {
            'id': 'run-1',
            'schedule_id': 'schedule-1',
            'job_id': 'job-1',
            'started_at': '2026-09-17T11:00:00Z',
            'heartbeat_at': '2026-09-17T11:00:05Z',
            'finished_at': None,
            'outcome': None,
            'counts': {'fetched': 3},
        },
        'next_due_at': '2026-09-17T12:00:00Z',
        'provider_secret_days_to_expiry': 12,
    }
    connection = {'id': 'connection-1', 'lifecycle': 'suspended:reauth', 'last_error': 'invalid_grant'}
    second = {**detail, 'id': 'schedule-2'}
    api.responses.extend(
        [
            response(
                {
                    'results': [
                        {'status': 200, 'body': {'key': 'kb-1'}},
                        {'status': 200, 'body': {'data': [detail], 'next_cursor': 'page-2'}},
                    ]
                }
            ),
            response({'results': [{'status': 200, 'body': {'data': [second], 'next_cursor': None}}]}),
            response({'results': [{'status': 200, 'body': connection}]}),
        ]
    )
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb-1/sync')
    assert result.status_code == 200
    assert result.json() == {'schedules': [{**detail, 'connection': connection}, {**second, 'connection': connection}]}
    assert json.loads(api.requests[0].content)['reads'][1]['query'] == {'collection_key': 'kb-1', 'limit': 200}
    assert json.loads(api.requests[1].content)['reads'][0]['query'] == {
        'collection_key': 'kb-1',
        'limit': 200,
        'cursor': 'page-2',
    }
    assert json.loads(api.requests[2].content)['reads'] == [{'resource': 'connection', 'connection_id': 'connection-1'}]
    # One connection fetch for two schedules sharing it, and no per-schedule call.
    assert len(api.refs) == 3
    assert_login_headers(api.requests)


@pytest.mark.parametrize(
    'operation',
    [
        'list',
        'get',
        'revoke',
        'authorize',
        'delete',
        'run',
        'retry_failed',
        'cancel',
        'suspend',
        'resume',
        'foreign',
        'unauthenticated',
    ],
)
def test_every_call_carries_the_users_assertion(api, operation, monkeypatch):
    """All calls carry fresh user assertions and mutations cannot cross a KB boundary."""
    prefix = '/api/v1/cloud-sync'
    if operation == 'unauthenticated':

        def reject():
            raise HTTPException(401)

        api.app.dependency_overrides[cloud_sync.get_verified_user] = reject
        assert api.browser.get(prefix + '/connections').status_code == 401
        assert api.browser.get(prefix + '/connect/done?connection=c&result=pending').status_code == 401
        assert not api.requests
        return
    if operation == 'list':
        api.responses.extend(
            [
                response({'data': [{'id': 'c'}], 'next_cursor': 'next'}),
                response({'data': [{'id': 'd'}], 'next_cursor': None}),
            ]
        )
        result = api.browser.get(prefix + '/connections')
        assert result.json() == [{'id': 'c'}, {'id': 'd'}]
    elif operation == 'get':
        api.responses.append(response({'id': 'c', 'lifecycle': 'pending', 'last_error': None}))
        result = api.browser.get(prefix + '/connections/c')
        assert result.json()['lifecycle'] == 'pending'
    elif operation == 'revoke':
        decline = AsyncMock()
        monkeypatch.setattr(cloud_sync.silent_connect, 'decline', decline)
        api.responses.append(response({'id': 'c', 'source_kind': 'outlook_mail'}))
        api.responses.append(httpx.Response(204))
        result = api.browser.delete(prefix + '/connections/c')
        assert result.status_code == 204
        # A disconnected provider is not connected again by the next Microsoft login.
        decline.assert_awaited_once_with('alice', 'outlook_mail')
    elif operation == 'authorize':
        api.responses.append(response({'id': 'c', 'source_kind': 'onedrive'}))
        api.responses.append(response({'authorize_url': 'https://provider.invalid/fresh'}))
        result = api.browser.post(prefix + '/connections/c/authorize')
        assert result.json()['authorize_url'].endswith('/fresh')
    else:
        api.responses.append(
            response(
                {
                    'id': 's',
                    'collection_key': 'corpus:drive',
                    'subscribers': ['foreign' if operation == 'foreign' else 'kb'],
                }
            )
        )
        path = prefix + '/knowledge/kb/schedules/s'
        if operation == 'foreign':
            result = api.browser.post(path + '/run')
            assert result.status_code == 404
            assert len(api.requests) == 1
        elif operation == 'delete':
            api.responses.append(httpx.Response(204))
            result = api.browser.delete(path)
            assert result.status_code == 204
        else:
            runs = operation in ('run', 'retry_failed')
            api.responses.append(response({'job_id': 'job-1'}, 201) if runs else httpx.Response(204))
            result = api.browser.post(path + '/' + operation)
            assert result.status_code == (201 if runs else 204)
            assert result.content == (b'{"job_id":"job-1"}' if runs else b'')
            wire_action = 'retry-failed' if operation == 'retry_failed' else operation
            assert api.requests[-1].url.path == '/v1/schedules/s/' + wire_action
    assert result.status_code < 300 or operation == 'foreign'
    api.link.assert_not_awaited()
    assert api.refs == ['owui:user:alice'] * len(api.requests)
    assert_login_headers(api.requests)


def assert_login_headers(requests):
    for index, request in enumerate(requests, 1):
        assert request.headers['Authorization'] == 'Bearer invalid-test-runtime-key'
        assert request.headers['X-Soev-User-Token'] == 'fictional-alice-token'
        assert 'X-Soev-' + 'Subject' not in request.headers
        if request.url.path == '/v1/chat/reads':
            assert request.method == 'POST' and 'Idempotency-Key' not in request.headers
        elif request.method != 'GET':
            assert request.headers['Idempotency-Key']


@pytest.mark.parametrize('provider', ['google_drive', 'onedrive'])
def test_reauthorize_sends_owner_email_only_for_google(api, provider):
    api.responses.extend(
        [
            response({'id': 'c', 'source_kind': provider}),
            response({'authorize_url': 'https://soev.invalid/oauth/start/attempt'}),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections/c/authorize')
    assert result.status_code == 200
    if provider == 'google_drive':
        assert json.loads(api.requests[-1].content) == {'owner_email': 'alice@example.com'}
    else:
        assert not api.requests[-1].content
    assert api.refs == ['owui:user:alice', 'owui:user:alice']
    assert_login_headers(api.requests)


@pytest.mark.parametrize(
    ('status', 'code'),
    [(403, 'policy_forbids'), (404, 'connection_not_found'), (409, 'connection_pending'), (422, 'invalid_field')],
)
def test_a_soev_api_policy_refusal_maps_to_403_with_its_code(api, status, code):
    """The client problem mapping preserves the upstream HTTP status and stable code."""
    api.responses.append(
        httpx.Response(
            status,
            json={'code': code, 'detail': 'Refused', 'constraint': 'provider'},
            headers={'Content-Type': 'application/problem+json'},
        )
    )
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': 'onedrive'})
    assert result.status_code == status
    assert result.json() == {'detail': {'code': code, 'detail': 'Refused', 'constraint': 'provider'}}


@pytest.mark.parametrize('key', ['kb-1', 'kb: space&plus+?=#é'])
def test_delete_forwards_the_kb_as_collection_key(api, key):
    """Unsubscribing encodes the KB query value without changing the corpus destination."""
    from urllib.parse import quote

    api.responses.extend(
        [
            response({'id': 's', 'collection_key': 'corpus:drive', 'subscribers': [key, 'other-kb']}),
            httpx.Response(204),
        ]
    )
    result = api.browser.delete(f'/api/v1/cloud-sync/knowledge/{quote(key, safe="")}/schedules/s')
    assert result.status_code == 204
    assert api.requests[-1].method == 'DELETE'
    assert api.requests[-1].url.path == '/v1/schedules/s'
    assert dict(api.requests[-1].url.params) == {'collection_key': key}
    assert_login_headers(api.requests)


@pytest.mark.parametrize('action', ['delete', 'run', 'retry_failed', 'cancel', 'suspend', 'resume'])
@pytest.mark.parametrize('subscribed', [False, True])
def test_actions_require_the_kb_to_subscribe(api, action, subscribed):
    """Every mutation checks subscribers even when the schedule destination equals the KB."""
    api.responses.append(
        response(
            {
                'id': 's',
                'collection_key': 'corpus:drive' if subscribed else 'kb',
                'subscribers': ['other-kb', 'kb'] if subscribed else ['other-kb'],
            }
        )
    )
    runs = action in ('run', 'retry_failed')
    if subscribed:
        api.responses.append(response({'job_id': 'j'}, 201) if runs else httpx.Response(204))
    path = '/api/v1/cloud-sync/knowledge/kb/schedules/s'
    result = api.browser.delete(path) if action == 'delete' else api.browser.post(path + '/' + action)
    assert result.status_code == ((201 if runs else 204) if subscribed else 404)
    assert len(api.requests) == (2 if subscribed else 1)
    if not subscribed:
        assert result.json()['detail']['code'] == 'connection_not_found'
    assert_login_headers(api.requests)


@pytest.mark.parametrize('field', ['label', 'path'])
@pytest.mark.parametrize('length', [512, 513])
def test_schedule_display_fields_are_forwarded_with_limits(api, field, length):
    """Display fields pass through at the limit and are rejected before I/O above it."""
    body = {'connection_id': 'c', 'kind': 'content', 'scope': {}, field: 'a' * length}
    if length == 512:
        api.responses.append(response({'id': 's'}, 201))
    result = api.browser.post('/api/v1/cloud-sync/knowledge/kb/schedules', json=body)
    assert result.status_code == (200 if length == 512 else 422)
    if length == 512:
        assert json.loads(api.requests[0].content) == {**body, 'collection_key': 'kb'}
    else:
        assert not api.requests


def test_schedule_create_forwards_label_and_path(api):
    """Picker display fields remain outside the deduplicated scope."""
    body = {
        'connection_id': 'c',
        'kind': 'content',
        'scope': {'drive_id': 'd', 'item_id': 'folder'},
        'label': 'Reports',
        'path': '/Team/Reports',
    }
    api.responses.append(response({'id': 's', **body}, 201))
    result = api.browser.post('/api/v1/cloud-sync/knowledge/kb/schedules', json=body)
    assert result.status_code == 200
    assert json.loads(api.requests[0].content) == {**body, 'collection_key': 'kb'}
    assert result.json()['label'] == 'Reports'
    assert result.json()['path'] == '/Team/Reports'
    assert_login_headers(api.requests)


def test_connection_usage_lists_subscribing_kbs(api):
    """Usage unions subscribers across every page and both schedule kinds as the owner."""
    api.responses.extend(
        [
            response({'id': 'c'}),
            response(
                {
                    'data': [
                        {'id': 's1', 'kind': 'content', 'subscribers': ['kb-1', 'kb-2']},
                        {'id': 's2', 'kind': 'acl_refresh', 'subscribers': ['kb-1', 'kb-2']},
                    ],
                    'next_cursor': 'next',
                }
            ),
            response({'data': [{'id': 's3', 'subscribers': ['kb-2', 'kb-3']}], 'next_cursor': None}),
        ]
    )
    result = api.browser.get('/api/v1/cloud-sync/connections/c/usage')
    assert result.status_code == 200
    assert result.json() == {'knowledge_ids': ['kb-1', 'kb-2', 'kb-3']}
    assert api.requests[0].url.path == '/v1/connections/c'
    assert api.requests[1].url.path == api.requests[2].url.path == '/v1/schedules'
    assert dict(api.requests[1].url.params) == {'connection_id': 'c'}
    assert dict(api.requests[2].url.params) == {'connection_id': 'c', 'cursor': 'next'}
    assert api.refs == ['owui:user:alice'] * 3
    assert_login_headers(api.requests)


def test_connection_usage_without_schedules_is_empty(api):
    """An unused account has no subscribing knowledge bases."""
    api.responses.extend([response({'id': 'c'}), response({'data': [], 'next_cursor': None})])
    result = api.browser.get('/api/v1/cloud-sync/connections/c/usage')
    assert result.status_code == 200
    assert result.json() == {'knowledge_ids': []}
    assert_login_headers(api.requests)


def test_connection_usage_refuses_an_inaccessible_connection(api):
    """A missing or foreign account is refused before schedules are listed."""
    api.responses.append(response({'code': 'connection_not_found', 'detail': 'No such connection'}, 404))
    result = api.browser.get('/api/v1/cloud-sync/connections/foreign/usage')
    assert result.status_code == 404
    assert len(api.requests) == 1
    assert_login_headers(api.requests)


def test_connection_usage_requires_a_verified_user(api):
    """Usage cannot expose subscribers without an authenticated subject."""

    def reject():
        raise HTTPException(401)

    api.app.dependency_overrides[cloud_sync.get_verified_user] = reject
    assert api.browser.get('/api/v1/cloud-sync/connections/c/usage').status_code == 401
    assert not api.requests


def test_skipped_items_list_failed_job_items(api):
    """Skipped items use the run id, keep the specific reason and resolve names across document pages."""
    api.responses.extend(
        [
            response({'key': 'kb'}),
            response({'id': 's', 'kind': 'content', 'subscribers': ['kb'], 'last_run': {'id': 'job-1'}}),
            response(
                {
                    'items': [
                        {'source_id': 'ok', 'title': 'Good.docx', 'status': 'succeeded', 'code': None},
                        {'source_id': 'large', 'title': None, 'status': 'failed', 'code': 'item_too_large'},
                        {
                            'source_id': 'unknown',
                            'title': None,
                            'status': 'skipped',
                            'code': 'unsupported_content_type',
                        },
                        {'source_id': 'waiting', 'title': None, 'status': 'pending', 'code': None},
                        {
                            'source_id': 'empty',
                            'title': 'Empty.pdf',
                            'status': 'skipped',
                            'code': 'empty_content',
                            'detail': 'empty_parsed_content',
                        },
                        {
                            'source_id': 'empty',
                            'title': 'Empty.pdf',
                            'status': 'skipped',
                            'code': 'empty_content',
                        },
                        {
                            'source_id': 'broken',
                            'title': 'Current.pdf',
                            'status': 'failed',
                            'code': 'processing_failed',
                            'reason': 'bundle_missing',
                        },
                        {
                            'source_id': 'odd',
                            'title': 'Odd.pdf',
                            'status': 'failed',
                            'code': 'internal_error',
                            'detail': 'Traceback: something broke',
                            'reason': 'Graph said no',
                        },
                        {
                            'source_id': 'slow',
                            'title': 'Slow.pdf',
                            'status': 'failed',
                            'code': 'internal_error',
                            'detail': 'timed_out',
                        },
                    ]
                }
            ),
            response({'data': [{'source_id': 'ok', 'filename': 'Good.docx'}], 'next_cursor': 'next'}),
            response(
                {
                    'data': [
                        {'source_id': 'large', 'title': 'Large.pdf'},
                        {'source_id': 'broken', 'title': 'Old.pdf'},
                    ],
                    'next_cursor': None,
                }
            ),
        ]
    )
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb/schedules/s/skipped')
    assert result.status_code == 200
    assert result.json() == [
        {'source_id': 'large', 'name': 'Large.pdf', 'code': 'item_too_large', 'reason': None},
        {'source_id': 'unknown', 'name': 'unknown', 'code': 'unsupported_content_type', 'reason': None},
        {'source_id': 'waiting', 'name': 'waiting', 'code': 'pending', 'reason': None},
        {'source_id': 'empty', 'name': 'Empty.pdf', 'code': 'empty_content', 'reason': None},
        {'source_id': 'broken', 'name': 'Current.pdf', 'code': 'processing_failed', 'reason': 'bundle_missing'},
        # Free text never reaches the browser: neither a detail nor a reason.
        {'source_id': 'odd', 'name': 'Odd.pdf', 'code': 'internal_error', 'reason': None},
        {'source_id': 'slow', 'name': 'Slow.pdf', 'code': 'timed_out', 'reason': None},
    ]
    assert api.requests[2].url.path == '/v1/jobs/job-1'
    assert dict(api.requests[2].url.params) == {'include_items': 'true'}
    assert api.requests[3].url.path == '/v1/collections/kb/documents'
    assert dict(api.requests[4].url.params) == {'cursor': 'next'}
    assert api.refs == ['owui:user:alice'] * 5
    assert_login_headers(api.requests)


def test_skipped_items_ignore_acl_refresh_echoes(api):
    """ACL refresh skips never trigger a job lookup or duplicate content failures."""
    api.responses.extend(
        [
            response({'key': 'kb'}),
            response({'id': 'acl', 'kind': 'acl_refresh', 'subscribers': ['kb'], 'last_run': {'id': 'acl-job'}}),
        ]
    )
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb/schedules/acl/skipped')
    assert result.status_code == 200
    assert result.json() == []
    assert len(api.requests) == 2
    assert_login_headers(api.requests)


@pytest.mark.parametrize('subscribed', [False, True])
def test_skipped_items_require_subscription_and_allow_no_run(api, subscribed):
    """A foreign schedule is refused and an unstarted schedule needs no job request."""
    api.responses.extend(
        [
            response({'key': 'kb'}),
            response(
                {'id': 's', 'kind': 'content', 'subscribers': ['kb'] if subscribed else ['other'], 'last_run': None}
            ),
        ]
    )
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb/schedules/s/skipped')
    assert result.status_code == (200 if subscribed else 404)
    if subscribed:
        assert result.json() == []
    assert len(api.requests) == 2
    assert_login_headers(api.requests)


def test_skipped_items_require_readable_knowledge(api):
    """An unreadable KB is refused before fetching its schedule or job."""
    api.responses.append(response({'code': 'collection_not_found', 'detail': 'No such collection'}, 404))
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb/schedules/s/skipped')
    assert result.status_code == 404
    assert len(api.requests) == 1


def test_policy_preserves_the_requesters_platform_login(api, monkeypatch) -> None:
    monkeypatch.setattr('open_webui.config.SOEV_API_URL', 'https://soev.invalid')
    policy = {
        'providers_enabled': ['onedrive', 'confluence'],
        'scope_shapes_allowed': {'onedrive': ['folder', 'file']},
        'min_cadence_minutes': 15,
        'default_cadence_minutes': 60,
    }
    api.responses.append(response({**policy, 'updated_by': 'admin', 'limits': {}}))
    result = api.browser.get('/api/v1/cloud-sync/policy')
    assert result.status_code == 200
    assert result.json() == policy
    assert len(api.requests) == 1
    request = api.requests[0]
    assert (request.method, request.url.path) == ('GET', '/v1/sync-policy')
    assert request.headers['Authorization'] == 'Bearer invalid-test-runtime-key'
    assert 'X-Soev-' + 'Subject' not in request.headers
    assert request.headers['X-Soev-User-Token'] == 'fictional-alice-token'
    assert api.refs == ['owui:user:alice']
    api.link.assert_not_awaited()


@pytest.mark.parametrize(('off', 'offered'), [([], ['onedrive', 'confluence']), (['onedrive'], ['confluence'])])
def test_nobody_syncs_from_a_service_that_is_off(api, off, offered) -> None:
    """The provider stays in the platform's policy; the browser hears only of what people can use."""
    policy = {
        'providers_enabled': ['onedrive', 'confluence'],
        'scope_shapes_allowed': {'onedrive': ['folder', 'file']},
        'min_cadence_minutes': 15,
        'default_cadence_minutes': 60,
    }
    api.responses.append(response({**policy, 'providers_off': off}))
    result = api.browser.get('/api/v1/cloud-sync/policy')
    assert result.status_code == 200
    assert result.json() == {**policy, 'providers_enabled': offered}


def test_policy_is_empty_without_soev_api(api, monkeypatch) -> None:
    monkeypatch.setattr('open_webui.config.SOEV_API_URL', '')
    result = api.browser.get('/api/v1/cloud-sync/policy')
    assert result.status_code == 200
    assert result.json() == {
        'providers_enabled': [],
        'scope_shapes_allowed': {},
        'min_cadence_minutes': None,
        'default_cadence_minutes': None,
    }
    cloud_sync.identity.build_client.assert_not_called()
    api.link.assert_not_awaited()


def test_policy_is_empty_without_cloud_sync_capability(api, platform_capabilities):
    platform_capabilities.discard('cloud_sync')
    result = api.browser.get('/api/v1/cloud-sync/policy')
    assert result.status_code == 200
    assert result.json()['providers_enabled'] == []
    assert not api.requests


@pytest.mark.parametrize('feature', ['cloud_sync', 'live_documents', 'live_mail'])
def test_connections_remain_available_for_each_connection_family(api, platform_capabilities, feature):
    platform_capabilities.intersection_update({feature})
    api.responses.append(response({'data': [], 'next_cursor': None}))
    assert api.browser.get('/api/v1/cloud-sync/connections').status_code == 200
    assert api.requests[0].url.path == '/v1/connections'


@pytest.mark.parametrize(
    'path,capability',
    [
        ('knowledge/kb/schedules/s/skipped', 'cloud_sync'),
        ('connections/c/live/live_documents', 'live_documents'),
        ('connections/c/live/mail', 'live_mail'),
        ('connections/c/usage', 'cloud_sync'),
    ],
)
def test_missing_capability_refuses_before_platform_calls(api, platform_capabilities, path, capability):
    platform_capabilities.discard(capability)
    result = api.browser.get(f'/api/v1/cloud-sync/{path}')
    assert result.status_code == 503
    assert result.json()['detail']['code'] == 'feature_unavailable'
    assert not api.requests
    api.link.assert_not_awaited()


def test_sync_status_without_cloud_sync_is_empty(api, platform_capabilities):
    """A tenant without cloud sync answers status with no schedules and no platform call."""
    platform_capabilities.discard('cloud_sync')
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb-local/sync')
    assert result.status_code == 200
    assert result.json() == {'schedules': []}
    assert not api.requests
    api.link.assert_not_awaited()


def test_sync_status_with_unknown_capabilities_still_refuses(api, platform_capabilities, monkeypatch):
    """An unread capability set is not taken as no cloud sync."""
    platform_capabilities.clear()
    monkeypatch.setattr(cloud_sync.capabilities, 'known', lambda: False)
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb-cloud/sync')
    assert result.status_code == 503
    assert result.json()['detail']['code'] == 'feature_unavailable'
    assert not api.requests


def test_sync_status_maps_a_platform_failure(api):
    """A platform error on a status read still reaches the browser as an error."""
    api.responses.append(response({'code': 'internal_error', 'detail': 'boom'}, 500))
    result = api.browser.get('/api/v1/cloud-sync/knowledge/kb-cloud/sync')
    assert result.status_code == 500
    assert result.json()['detail']['code'] == 'upstream_error'


def test_no_connection_capabilities_refuses_connection_routes(api, platform_capabilities):
    platform_capabilities.clear()
    result = api.browser.get('/api/v1/cloud-sync/connections')
    assert result.status_code == 503
    assert result.json()['detail']['code'] == 'feature_unavailable'
    assert not api.requests


def test_policy_preserves_upstream_forbidden_code(api, monkeypatch) -> None:
    monkeypatch.setattr('open_webui.config.SOEV_API_URL', 'https://soev.invalid')
    api.responses.append(
        httpx.Response(
            403,
            json={'code': 'forbidden', 'detail': 'Policy denied'},
            headers={'Content-Type': 'application/problem+json'},
        )
    )
    result = api.browser.get('/api/v1/cloud-sync/policy')
    assert result.status_code == 403
    assert result.json() == {'detail': {'code': 'forbidden', 'detail': 'Policy denied'}}
    api.link.assert_not_awaited()
    assert api.refs == ['owui:user:alice']


def test_policy_requires_a_verified_user(api) -> None:
    def deny() -> None:
        raise HTTPException(status_code=401, detail='Not authenticated')

    api.app.dependency_overrides[cloud_sync.get_verified_user] = deny
    assert api.browser.get('/api/v1/cloud-sync/policy').status_code == 401
    cloud_sync.identity.build_client.assert_not_called()


@pytest.mark.parametrize('provider,family', [('onedrive', 'live_documents'), ('outlook_mail', 'mail')])
@pytest.mark.parametrize('lifecycle', ['enabled', 'suspended', 'missing'])
def test_live_document_grant_enable_uses_owned_connection(api, lifecycle, provider, family):
    """Only a user's OneDrive grant is reused, resumed or created with the document family."""
    grant = {'id': 'g', 'families': [family], 'lifecycle': lifecycle}
    api.responses.extend(
        [
            response({'id': 'c', 'source_kind': provider}),
            response({'data': [] if lifecycle == 'missing' else [grant]}),
        ]
    )
    if lifecycle != 'enabled':
        api.responses.append(response({**grant, 'lifecycle': 'enabled'}))
    result = api.browser.post(f'/api/v1/cloud-sync/connections/c/live/{family}')
    assert result.status_code == 200 and result.json()['lifecycle'] == 'enabled'
    assert all(r.headers.get('X-Soev-User-Token') for r in api.requests)
    if lifecycle == 'missing':
        assert json.loads(api.requests[-1].content) == {'families': [family]}
        assert api.requests[-1].headers['Idempotency-Key'] == f'live:{family}:c'
    elif lifecycle == 'suspended':
        assert api.requests[-1].method == 'PATCH'
        assert json.loads(api.requests[-1].content) == {'enabled': True}


def test_live_document_grant_is_provider_neutral(api):
    """The platform decides which providers can grant the document family."""
    grant = {'id': 'g', 'families': ['live_documents'], 'lifecycle': 'enabled'}
    api.responses.extend([response({'id': 'c', 'source_kind': 'google_drive'}), response({'data': [grant]})])
    result = api.browser.post('/api/v1/cloud-sync/connections/c/live/live_documents')
    assert result.status_code == 200 and result.json() == grant


@pytest.mark.parametrize('key', ['kb-1', 'kb: space&plus+?=#é'])
def test_sync_all_runs_the_kbs_schedules_in_one_call(api, key):
    """Sync all forwards the KB as collection key and returns per-schedule outcomes."""
    from urllib.parse import quote

    runs = {
        'data': [
            {'schedule_id': 'a', 'job_id': 'j', 'code': None},
            {'schedule_id': 'b', 'job_id': None, 'code': 'run_too_soon'},
        ]
    }
    api.responses.append(response(runs))
    result = api.browser.post(f'/api/v1/cloud-sync/knowledge/{quote(key, safe="")}/sync')
    assert result.status_code == 200
    assert result.json() == runs
    assert api.requests[0].method == 'POST'
    assert api.requests[0].url.raw_path.decode() == f'/v1/collections/{quote(key, safe="")}/sync'
    assert api.requests[0].headers['Idempotency-Key']
    assert_login_headers(api.requests)


@pytest.mark.parametrize('operation', ['list', 'add', 'duplicate', 'remove'])
def test_shared_mailbox_proxies_use_the_users_identity(api, operation):
    mailbox = {'address': 'gedeeld@example.test', 'added_at': '2026-10-31T12:00:00Z'}
    path = '/api/v1/cloud-sync/connections/c/mailboxes'
    upstream = '/v1/connections/c/mailboxes'
    if operation == 'list':
        body = {'enabled': True, 'consented': False, 'mailboxes': [mailbox]}
        api.responses.append(response(body))
        result = api.browser.get(path)
        assert result.json() == body
    elif operation == 'remove':
        api.responses.append(httpx.Response(204))
        result = api.browser.delete(path + '/gedeeld%40example.test')
        assert result.status_code == 204
        assert not result.content
        upstream += '/gedeeld@example.test'
    else:
        api.responses.append(response(mailbox, 201 if operation == 'add' else 200))
        result = api.browser.post(path, json={'address': mailbox['address']})
        assert result.json() == mailbox
        assert json.loads(api.requests[0].content) == {'address': mailbox['address']}
    assert result.is_success
    assert api.requests[0].url.path == upstream
    assert api.refs == ['owui:user:alice']
    assert_login_headers(api.requests)


@pytest.mark.parametrize('method', ['GET', 'POST', 'DELETE'])
@pytest.mark.parametrize(
    'status,code,constraint',
    [
        (403, 'policy_forbids', None),
        (403, 'mailbox_access_denied', None),
        (409, 'reconsent_required', None),
        (409, 'mailbox_limit', None),
        (409, 'connection_required', None),
        (422, 'invalid_field', 'address:email'),
        (422, 'invalid_field', 'address:own_mailbox'),
    ],
)
def test_shared_mailbox_refusals_keep_their_code(api, method, status, code, constraint):
    problem = {'code': code, 'detail': 'Refused', **({'constraint': constraint} if constraint else {})}
    api.responses.append(httpx.Response(status, json=problem, headers={'Content-Type': 'application/problem+json'}))
    path = '/api/v1/cloud-sync/connections/c/mailboxes'
    if method == 'DELETE':
        path += '/gedeeld%40example.test'
    result = api.browser.request(
        method, path, **({'json': {'address': 'gedeeld@example.test'}} if method == 'POST' else {})
    )
    assert result.status_code == status
    assert result.json()['detail'] == problem
    assert_login_headers(api.requests)


@pytest.mark.parametrize('method', ['GET', 'POST', 'DELETE'])
def test_shared_mailboxes_require_live_mail_and_a_verified_user(api, platform_capabilities, method):
    path = '/api/v1/cloud-sync/connections/c/mailboxes'
    if method == 'DELETE':
        path += '/gedeeld%40example.test'
    kwargs = {'json': {'address': 'gedeeld@example.test'}} if method == 'POST' else {}
    platform_capabilities.discard('live_mail')
    assert api.browser.request(method, path, **kwargs).status_code == 503

    def reject():
        raise HTTPException(401)

    api.app.dependency_overrides[cloud_sync.get_verified_user] = reject
    assert api.browser.request(method, path, **kwargs).status_code == 401
    assert not api.requests
    api.link.assert_not_awaited()


def test_outlook_silent_reauthorization_uses_the_signed_in_email(api):
    api.app.dependency_overrides[cloud_sync.get_verified_user] = lambda: SimpleNamespace(
        id='alice', role='user', email='gebruiker@example.test'
    )
    api.responses.extend(
        [
            response({'id': 'c', 'source_kind': 'outlook_mail', 'lifecycle': 'enabled'}),
            response({'authorize_url': 'https://provider.invalid/silent'}),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections/c/authorize', json={'silent': True})
    assert result.status_code == 200
    assert json.loads(api.requests[1].content) == {'silent': True, 'owner_email': 'gebruiker@example.test'}
    assert_login_headers(api.requests)


def test_silent_interaction_keeps_the_popup_for_interactive_consent(api):
    page = api.browser.get('/api/v1/cloud-sync/connect/done?connection=c&result=interaction_required')
    assert page.status_code == 200
    assert 'window.close();' not in page.text
    assert '"result": "interaction_required"' in page.text
    assert 'setTimeout(' not in page.text
    assert '<h1>One more step…</h1>' in page.text


# [Gradient] Personal MCP servers: each person signs in with their own account (decision 55).
SERVER = '00000000-0000-4000-8000-0000000000aa'


@pytest.fixture
def agent_route(monkeypatch):
    monkeypatch.setattr(cloud_sync.env, 'AGENT_API_ENABLED', True)


def problem(status, code, constraint=None):
    body = {'code': code, 'detail': 'Refused', **({'constraint': constraint} if constraint else {})}
    return httpx.Response(status, json=body, headers={'Content-Type': 'application/problem+json'})


def test_connecting_a_personal_server_names_it_and_starts_its_sign_in(api):
    """Connect creates (or finds) the person's connection to that server, then authorizes it without a body."""
    api.responses.extend(
        [
            response({'id': 'conn-mcp', 'source_kind': 'mcp', 'lifecycle': 'pending'}, 201),
            response({'authorize_url': 'https://idp.invalid/authorize', 'expires_at': '2026-12-01T12:00:00Z'}),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': 'mcp', 'server_id': SERVER})
    assert result.status_code == 200
    assert result.json() == {'connection_id': 'conn-mcp', 'authorize_url': 'https://idp.invalid/authorize'}
    assert [(request.method, request.url.path) for request in api.requests] == [
        ('POST', '/v1/connections'),
        ('POST', '/v1/connections/conn-mcp/authorize'),
    ]
    assert json.loads(api.requests[0].content) == {
        'source_kind': 'mcp',
        'credential_kind': 'user_oauth',
        'server_id': SERVER,
    }
    assert not api.requests[1].content
    assert api.refs == ['owui:user:alice', 'owui:user:alice']
    assert_login_headers(api.requests)


@pytest.mark.parametrize(
    'connection,authorizes',
    [
        ({'lifecycle': 'enabled'}, False),
        ({'lifecycle': 'suspended:reauth'}, True),
        ({'lifecycle': 'enabled', 'last_error': 'reauth_required'}, True),
    ],
)
def test_connecting_a_personal_server_again_reuses_the_persons_connection(api, connection, authorizes):
    """soev-api answers 200 with the person's own connection; only one that needs it gets a sign-in."""
    api.responses.append(response({'id': 'conn-own', 'source_kind': 'mcp', **connection}))
    if authorizes:
        api.responses.append(response({'authorize_url': 'https://idp.invalid/again'}))
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': 'mcp', 'server_id': SERVER})
    assert result.status_code == 200
    assert result.json() == {
        'connection_id': 'conn-own',
        'authorize_url': 'https://idp.invalid/again' if authorizes else None,
    }
    assert len(api.requests) == (2 if authorizes else 1)


@pytest.mark.parametrize(
    'body',
    [
        {'provider': 'mcp'},
        {'provider': 'mcp', 'server_id': None},
        {'provider': 'mcp', 'server_id': 'not-a-server'},
        {'provider': 'mcp', 'server_id': ''},
        {'provider': 'onedrive', 'server_id': SERVER},
        {'provider': 'mcp', 'server_id': SERVER, 'owner_email': 'alice@example.com'},
    ],
)
def test_a_server_is_named_exactly_for_mcp(api, body):
    """`mcp` needs its server's id and every other provider refuses one, before soev-api is called."""
    result = api.browser.post('/api/v1/cloud-sync/connections', json=body)
    assert result.status_code == 422
    assert not api.requests


@pytest.mark.parametrize(
    'status,code,constraint',
    [(404, 'not_found', None), (422, 'invalid_field', 'server_id:required'), (403, 'policy_forbids', None)],
)
def test_a_refused_personal_connection_keeps_its_code(api, status, code, constraint):
    """A server that is not the tenant's personal server (404) and soev-api's other refusals pass through."""
    api.responses.append(problem(status, code, constraint))
    result = api.browser.post('/api/v1/cloud-sync/connections', json={'provider': 'mcp', 'server_id': SERVER})
    assert result.status_code == status
    assert result.json()['detail'] == {
        'code': code,
        'detail': 'Refused',
        **({'constraint': constraint} if constraint else {}),
    }
    assert len(api.requests) == 1


@pytest.mark.parametrize(
    'reason', ['issuer_mismatch', 'registration_missing', 'metadata_not_found', 'server_unavailable']
)
def test_a_refused_sign_in_keeps_its_reason_for_the_browser(api, reason):
    """soev-connect's reason reaches the browser as the constraint; soev-api's 5xx detail does not."""
    api.responses.extend(
        [
            response({'id': 'conn-mcp', 'source_kind': 'mcp', 'lifecycle': 'suspended:reauth'}),
            problem(503, 'service_unavailable', f'mcp_sign_in:{reason}'),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections/conn-mcp/authorize')
    assert result.status_code == 503
    assert result.json()['detail'] == {
        'code': 'service_unavailable',
        'detail': 'soev-api returned HTTP 503',
        'constraint': f'mcp_sign_in:{reason}',
    }
    assert not api.requests[1].content


def test_reconnecting_a_revoked_personal_connection_is_refused(api):
    api.responses.extend(
        [
            response({'id': 'conn-mcp', 'source_kind': 'mcp', 'lifecycle': 'revoked'}),
            problem(422, 'invalid_field', 'lifecycle'),
        ]
    )
    result = api.browser.post('/api/v1/cloud-sync/connections/conn-mcp/authorize')
    assert result.status_code == 422
    assert result.json()['detail']['constraint'] == 'lifecycle'


def test_disconnecting_a_personal_server_revokes_the_persons_connection(api, monkeypatch):
    """Disconnect deletes the person's own connection with an idempotency key, as for every provider."""
    decline = AsyncMock()
    monkeypatch.setattr(cloud_sync.silent_connect, 'decline', decline)
    api.responses.extend([response({'id': 'conn-mcp', 'source_kind': 'mcp'}), httpx.Response(204)])
    result = api.browser.delete('/api/v1/cloud-sync/connections/conn-mcp')
    assert result.status_code == 204
    assert [(request.method, request.url.path) for request in api.requests] == [
        ('GET', '/v1/connections/conn-mcp'),
        ('DELETE', '/v1/connections/conn-mcp'),
    ]
    assert api.requests[1].headers['Idempotency-Key']
    decline.assert_awaited_once_with('alice', 'mcp')
    assert_login_headers(api.requests)


PERSONAL = {
    'servers': [
        {'id': SERVER, 'name': 'Fictional Ledger', 'sign_in': 'required', 'connection_id': 'conn-mcp'},
        {
            'id': '00000000-0000-4000-8000-0000000000bb',
            'name': 'Fictional Atlas',
            'sign_in': 'connected',
            'connection_id': 'conn-two',
        },
        {
            'id': '00000000-0000-4000-8000-0000000000cc',
            'name': 'Fictional Notes',
            'sign_in': 'required',
            'connection_id': None,
        },
    ]
}


def test_personal_servers_are_listed_as_the_person(api, agent_route):
    api.responses.append(response(PERSONAL))
    result = api.browser.get('/api/v1/cloud-sync/mcp-servers')
    assert result.status_code == 200
    assert result.json() == PERSONAL
    assert [(request.method, request.url.path) for request in api.requests] == [('GET', '/v1/mcp-servers')]
    assert api.refs == ['owui:user:alice']
    assert_login_headers(api.requests)


def test_without_the_agent_route_no_personal_server_is_listed(api):
    """Personal servers serve only the agent route: without it the list is empty and soev-api is not asked."""
    result = api.browser.get('/api/v1/cloud-sync/mcp-servers')
    assert result.status_code == 200
    assert result.json() == {'servers': []}
    assert not api.requests


@pytest.mark.parametrize(
    'payload',
    [
        {},
        {'servers': {}},
        {'servers': [{**PERSONAL['servers'][0], 'id': 'not-a-server'}]},
        {'servers': [{**PERSONAL['servers'][0], 'sign_in': 'maybe'}]},
        {'servers': [{**PERSONAL['servers'][0], 'connection_id': 7}]},
        {'servers': [{**PERSONAL['servers'][0], 'token': 'never expose'}]},
        {'servers': [], 'next_cursor': 'never expose'},
    ],
)
def test_an_invalid_personal_server_list_is_refused_without_its_contents(api, agent_route, payload):
    api.responses.append(response(payload))
    result = api.browser.get('/api/v1/cloud-sync/mcp-servers')
    assert result.status_code == 502
    assert 'never expose' not in result.text and 'not-a-server' not in result.text


@pytest.mark.parametrize('status,code', [(403, 'policy_forbids'), (404, 'not_found'), (503, 'service_unavailable')])
def test_a_refused_personal_server_list_keeps_its_code(api, agent_route, status, code):
    api.responses.append(problem(status, code))
    result = api.browser.get('/api/v1/cloud-sync/mcp-servers')
    assert result.status_code == status
    assert result.json()['detail']['code'] == code


def test_personal_servers_require_a_verified_user(api, agent_route):
    def reject():
        raise HTTPException(401)

    api.app.dependency_overrides[cloud_sync.get_verified_user] = reject
    assert api.browser.get('/api/v1/cloud-sync/mcp-servers').status_code == 401
    assert not api.requests


def test_personal_servers_need_soev_api_with_the_agent_route(api, agent_route, monkeypatch):
    monkeypatch.setattr('open_webui.config.SOEV_API_URL', '')
    with pytest.raises(cloud_sync.SoevApiError) as refused:
        api.browser.get('/api/v1/cloud-sync/mcp-servers')
    assert refused.value.code == 'soev_not_configured'
    assert not api.requests


@pytest.mark.parametrize(
    'method,path,kwargs',
    [
        ('GET', '/connections', {}),
        ('GET', '/connections/conn-mcp', {}),
        ('POST', '/connections', {'json': {'provider': 'mcp', 'server_id': SERVER}}),
        ('POST', '/connections/conn-mcp/authorize', {}),
        ('DELETE', '/connections/conn-mcp', {}),
        ('GET', '/mcp-servers', {}),
    ],
)
def test_the_agent_route_keeps_connection_routes_without_a_connection_capability(
    api, platform_capabilities, agent_route, method, path, kwargs
):
    """A tenant with personal servers and no cloud sync or live family still signs in, reconnects and disconnects."""
    platform_capabilities.clear()
    api.responses.append(problem(404, 'not_found'))
    result = api.browser.request(method, '/api/v1/cloud-sync' + path, **kwargs)
    assert result.status_code == 404
    assert len(api.requests) == 1


@pytest.mark.parametrize(
    'path', ['connections/c/usage', 'connections/c/live/live_documents', 'connections/c/mailboxes']
)
def test_the_agent_route_opens_no_family_route(api, platform_capabilities, agent_route, path):
    platform_capabilities.clear()
    result = api.browser.get(f'/api/v1/cloud-sync/{path}')
    assert result.status_code == 503
    assert result.json()['detail']['code'] == 'feature_unavailable'
    assert not api.requests
