from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from open_webui.soev.client import ChatEvent, SoevApiError

pytestmark = pytest.mark.usefixtures('platform_capabilities')

STATE = {'status': 'ready', 'title': 'Weekoverleg'}


class FakeSoev:
    def __init__(self, *, fail: SoevApiError | None = None, thread: dict | None = None):
        self.calls: list[tuple] = []
        self.fail = fail
        self.thread = thread
        self.closed = False
        self.frames: list = [ChatEvent('meeting_state', {})]

    def _maybe_fail(self):
        if self.fail is not None:
            raise self.fail

    async def get(self, path, *, as_user=None, params=None):
        self.calls.append(('GET', path, as_user, params))
        self._maybe_fail()
        if path.startswith('/v1/chat/threads/'):
            return self.thread
        return {'data': [{'name': 'meeting', 'kind': 'surface'}]}

    async def post_bytes(self, path, body, *, as_user, params=None):
        self.calls.append(('POST_BYTES', path, as_user, params, len(body)))
        self._maybe_fail()
        return {'id': 'a' * 32, 'size': len(body)}

    async def chat_delete(self, path, *, as_user):
        self.calls.append(('DELETE', path, as_user))
        self._maybe_fail()

    async def chat_stream(self, path, body, *, as_user, thread_id=None, after=0):
        self.calls.append(('STREAM', path, as_user, body, thread_id))
        self._maybe_fail()
        try:
            yield ChatEvent('connection', {'thread_id': thread_id or 'thr-new'})
            for event in self.frames:
                if isinstance(event, SoevApiError):
                    raise event
                yield event
        finally:
            self.closed = True


def _client(monkeypatch, fake=None, *, enabled=True, permitted=True, url='http://soev-api'):
    from open_webui import config
    from open_webui.main import soev_not_configured_handler
    from open_webui.routers import meetings
    from open_webui.soev.availability import SoevNotConfigured
    from open_webui.utils.auth import get_verified_user

    monkeypatch.setattr(meetings, 'is_feature_enabled', lambda feature: enabled if feature == 'meetings' else True)

    async def allowed(user):
        return permitted

    monkeypatch.setattr(meetings, 'meetings_allowed', allowed)
    monkeypatch.setattr(config, 'SOEV_API_URL', url)
    app = FastAPI(exception_handlers={SoevNotConfigured: soev_not_configured_handler})
    app.include_router(meetings.router, prefix='/api/v1/meetings')
    user = SimpleNamespace(id='u1', role='admin', email='u@example.com', name='U')
    app.dependency_overrides[get_verified_user] = lambda: user
    if fake is not None:
        app.dependency_overrides[meetings.caller] = lambda: meetings.Caller(fake, 'owui:user:u1')
    return TestClient(app, raise_server_exceptions=False)


def test_meetings_are_refused_for_admins_when_the_flag_is_off(monkeypatch):
    """The tenant gate binds admins."""
    client = _client(monkeypatch, enabled=False)
    assert client.get('/api/v1/meetings/agents').status_code == 403


def test_meetings_are_refused_without_the_permission(monkeypatch):
    """The user's permission binds admins too, on reads and writes."""
    client = _client(monkeypatch, permitted=False)
    assert client.get('/api/v1/meetings/agents').status_code == 403
    assert client.get('/api/v1/meetings').status_code == 403
    assert client.get('/api/v1/meetings/m1').status_code == 403
    assert client.post('/api/v1/meetings', json={'input': {'type': 'start'}}).status_code == 403
    assert client.delete('/api/v1/meetings/m1').status_code == 403


def test_meetings_need_soev_api(monkeypatch):
    """Without soev-api there is nothing to forward to."""
    client = _client(monkeypatch, url='')
    response = client.get('/api/v1/meetings/agents')
    assert response.status_code == 503
    assert response.json()['detail']['code'] == 'soev_not_configured'


def test_meetings_need_advertised_capability(monkeypatch, platform_capabilities):
    platform_capabilities.discard('meetings')
    client = _client(monkeypatch)
    response = client.get('/api/v1/meetings/agents')
    assert response.status_code == 503
    assert response.json()['detail']['code'] == 'feature_unavailable'


def test_agents_and_list_forward_as_the_caller(monkeypatch):
    """Discovery and listing go to soev-api unchanged, the list scoped to the meeting agent."""
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    assert client.get('/api/v1/meetings/agents').json()['data'][0]['name'] == 'meeting'
    assert client.get('/api/v1/meetings', params={'limit': 5}).status_code == 200
    assert client.get('/api/v1/meetings', params={'include': 'status'}).status_code == 200
    assert client.get('/api/v1/meetings', params={'include': 'x&y'}).status_code == 422
    assert fake.calls == [
        ('GET', '/v1/agents', 'owui:user:u1', None),
        ('GET', '/v1/chat/threads', 'owui:user:u1', {'agent': 'meeting', 'limit': 5}),
        ('GET', '/v1/chat/threads', 'owui:user:u1', {'agent': 'meeting', 'include': 'status'}),
    ]


def test_start_opens_a_meeting_thread_and_returns_once_accepted(monkeypatch):
    """Start forwards the input to the meeting agent and stops following after acceptance."""
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    start = {'type': 'start', 'title': 'Weekoverleg', 'consent': {'text_version': '2026-10-07', 'at': 'now'}}
    response = client.post('/api/v1/meetings', json={'input': start})
    assert response.status_code == 201, response.text
    assert response.json() == {'id': 'thr-new'}
    assert fake.calls == [('STREAM', '/v1/chat/threads', 'owui:user:u1', {'agent': 'meeting', 'input': start}, None)]
    assert fake.closed


def test_inputs_forward_to_the_thread(monkeypatch):
    """Inputs go to the thread's inputs route unchanged."""
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    response = client.post('/api/v1/meetings/thr-1/inputs', json={'input': {'type': 'action', 'kind': 'summary'}})
    assert response.status_code == 202, response.text
    assert fake.calls == [
        (
            'STREAM',
            '/v1/chat/threads/thr-1/inputs',
            'owui:user:u1',
            {'input': {'type': 'action', 'kind': 'summary'}},
            'thr-1',
        )
    ]


def test_busy_thread_conflict_reaches_the_client(monkeypatch):
    """A 409 while a turn runs is passed on so the recorder retries."""
    fake = FakeSoev(fail=SoevApiError(409, 'turn_running', 'A turn is running'))
    client = _client(monkeypatch, fake)
    response = client.post('/api/v1/meetings/thr-1/inputs', json={'input': {'type': 'chunk', 'seq': 1}})
    assert response.status_code == 409
    assert response.json()['detail'] == {'code': 'turn_running', 'detail': 'A turn is running'}


def test_get_returns_the_latest_meeting_state(monkeypatch):
    """Only the last meeting_state snapshot is returned, with the thread's run state."""
    events = [
        {'type': 'input', 'payload': {}},
        {'type': 'meeting_state', 'payload': {'status': 'recording'}},
        {'type': 'meeting_state', 'payload': STATE},
        {'type': 'model_output', 'payload': {}},
    ]
    fake = FakeSoev(thread={'thread_id': 'thr-1', 'status': {'state': 'idle', 'position': 4}, 'events': events})
    client = _client(monkeypatch, fake)
    response = client.get('/api/v1/meetings/thr-1')
    assert response.json() == {'status': 'idle', 'state': STATE}


def test_get_without_state_yet(monkeypatch):
    """A thread whose first turn has not produced a snapshot reads as no state."""
    fake = FakeSoev(thread={'thread_id': 'thr-1', 'status': {'state': 'running', 'position': 1}, 'events': []})
    client = _client(monkeypatch, fake)
    assert client.get('/api/v1/meetings/thr-1').json() == {'status': 'running', 'state': None}


def test_delete_forwards_and_maps_not_found(monkeypatch):
    """Delete goes to the thread; a missing thread stays a 404."""
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    assert client.delete('/api/v1/meetings/thr-1').status_code == 204
    assert fake.calls == [('DELETE', '/v1/chat/threads/thr-1', 'owui:user:u1')]
    fake.fail = SoevApiError(404, 'not_found', 'No such thread')
    assert client.delete('/api/v1/meetings/thr-1').status_code == 404


def test_audio_is_forwarded_with_its_name(monkeypatch):
    """Audio bytes pass through to soev-api's audio store."""
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    response = client.post('/api/v1/meetings/audio', params={'name': 'chunk-1.webm'}, content=b'\x1a\x45\xdf\xa3' * 10)
    assert response.status_code == 201, response.text
    assert fake.calls == [('POST_BYTES', '/v1/audio', 'owui:user:u1', {'name': 'chunk-1.webm'}, 40)]


def test_a_later_piece_names_the_upload_it_continues(monkeypatch):
    """A recording larger than one upload goes up in pieces; each later one says which upload it continues."""
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    head = 'a' * 32
    response = client.post(
        '/api/v1/meetings/audio', params={'name': 'meeting-1.webm', 'continues': head}, content=b'the bytes that follow'
    )
    assert response.status_code == 201, response.text
    assert fake.calls == [
        ('POST_BYTES', '/v1/audio', 'owui:user:u1', {'name': 'meeting-1.webm', 'continues': head}, 21)
    ]
    malformed = client.post('/api/v1/meetings/audio', params={'name': 'x.webm', 'continues': '../x'}, content=b'x')
    assert malformed.status_code == 422
    assert len(fake.calls) == 1


@pytest.mark.parametrize('declared', [True, False])
def test_audio_over_64_mib_is_refused(monkeypatch, declared):
    """The cap holds whether or not the client declares a length."""
    from open_webui.routers import meetings

    monkeypatch.setattr(meetings, 'MAX_AUDIO_BYTES', 16)
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    body = b'x' * 17
    content = body if declared else iter([body[:8], body[8:]])
    response = client.post('/api/v1/meetings/audio', params={'name': 'a.webm'}, content=content)
    assert response.status_code == 413
    assert fake.calls == []


def test_upstream_errors_keep_status_and_code(monkeypatch):
    """soev-api problems map to the same status with code and detail."""
    fake = FakeSoev(fail=SoevApiError(403, 'agent_not_allowed', 'Agent not allowed', retry_after='3'))
    client = _client(monkeypatch, fake)
    response = client.get('/api/v1/meetings/agents')
    assert response.status_code == 403
    assert response.json()['detail'] == {'code': 'agent_not_allowed', 'detail': 'Agent not allowed'}
    assert response.headers['Retry-After'] == '3'


def test_a_refused_start_names_the_agents_reason(monkeypatch):
    """A start the meeting agent refuses keeps its constraint, so the page can say why in the user's language."""
    refusal = SoevApiError(422, 'invalid_field', "does not transcribe 'tr'", 'chat:language_unsupported')
    client = _client(monkeypatch, FakeSoev(fail=refusal))
    start = {'type': 'start', 'language': 'tr', 'consent': {'text_version': '2026-10-07', 'at': 'now'}}
    response = client.post('/api/v1/meetings', json={'input': start})
    assert response.status_code == 422
    assert response.json()['detail'] == {
        'code': 'invalid_field',
        'detail': "does not transcribe 'tr'",
        'constraint': 'chat:language_unsupported',
    }


SSE = {'Accept': 'text/event-stream'}


def test_inputs_stream_the_turn_when_asked(monkeypatch):
    """With Accept: text/event-stream the turn's frames pass through in order, ids kept."""
    fake = FakeSoev()
    fake.frames = [
        ChatEvent('input', {'type': 'input'}, 4),
        ChatEvent('meeting_state', {'type': 'meeting_state', 'payload': {'pending_action': 'summary'}}, 5),
        ChatEvent('delta', {'text': 'Kort '}),
        ChatEvent('delta', {'text': 'overleg.'}),
        ChatEvent('meeting_state', {'type': 'meeting_state', 'payload': {'pending_action': None}}, 6),
        ChatEvent('status', {'state': 'idle', 'position': 6}),
    ]
    client = _client(monkeypatch, fake)
    body = {'input': {'type': 'action', 'kind': 'summary', 'template_id': None}}
    with client.stream('POST', '/api/v1/meetings/thr-1/inputs', json=body, headers=SSE) as response:
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/event-stream')
        text = ''.join(response.iter_text())
    frames = [frame for frame in text.split('\n\n') if frame]
    assert [line.split(': ', 1)[1] for frame in frames for line in frame.split('\n') if line.startswith('event:')] == [
        'input',
        'meeting_state',
        'delta',
        'delta',
        'meeting_state',
        'status',
    ]
    assert frames[0].startswith('id: 4\nevent: input\n')
    assert frames[2] == 'event: delta\ndata: {"text":"Kort "}'
    assert fake.closed


def test_stream_refusal_before_the_turn_keeps_its_status(monkeypatch):
    """A busy thread still answers 409 before any stream starts."""
    fake = FakeSoev(fail=SoevApiError(409, 'turn_running', 'A turn is running'))
    client = _client(monkeypatch, fake)
    response = client.post('/api/v1/meetings/thr-1/inputs', json={'input': {'type': 'retry'}}, headers=SSE)
    assert response.status_code == 409


def test_stream_failure_mid_turn_ends_with_an_error_frame(monkeypatch):
    """A dropped upstream ends the stream with an error frame instead of a broken connection."""
    fake = FakeSoev()
    fake.frames = [
        ChatEvent('delta', {'text': 'a'}),
        SoevApiError(502, 'service_unavailable', 'Chat stream disconnected'),
    ]
    client = _client(monkeypatch, fake)
    response = client.post('/api/v1/meetings/thr-1/inputs', json={'input': {'type': 'retry'}}, headers=SSE)
    assert response.text.endswith(
        'event: error\ndata: {"code":"service_unavailable","detail":"Chat stream disconnected"}\n\n'
    )
    assert fake.closed


@pytest.mark.parametrize('meeting_id', ['%2E', '%2E%2E'])
def test_a_dot_segment_meeting_id_never_reaches_soev_api(monkeypatch, meeting_id):
    """`..` would resolve /v1/chat/threads/../inputs to /v1/chat/inputs upstream."""
    fake = FakeSoev(thread={'status': {'state': 'idle'}, 'events': []})
    client = _client(monkeypatch, fake)
    assert client.get(f'/api/v1/meetings/{meeting_id}').status_code == 404
    assert client.post(f'/api/v1/meetings/{meeting_id}/inputs', json={'input': {'type': 'retry'}}).status_code == 404
    assert client.delete(f'/api/v1/meetings/{meeting_id}').status_code == 404
    assert fake.calls == []


def _meeting_model(monkeypatch, chosen: str, listed: list[str]):
    from open_webui.routers import meetings

    async def configured(key, default=None):
        return chosen if key == meetings.MODEL else default

    async def catalog():
        return [{'id': model_id} for model_id in listed]

    monkeypatch.setattr(meetings.Config, 'get', configured)
    monkeypatch.setattr(meetings.model_catalog, 'catalog', catalog)


def test_inputs_run_on_the_admins_meeting_model(monkeypatch):
    """[Gradient] The admin's meeting model goes with every input, so summaries do not run on the chat default."""
    _meeting_model(monkeypatch, 'mistralai/mistral-large', ['google/gemma', 'mistralai/mistral-large'])
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    start = {'type': 'start', 'consent': {'text_version': '2026-12-08', 'at': 'now'}}
    assert client.post('/api/v1/meetings', json={'input': start}).status_code == 201
    action = {'type': 'action', 'kind': 'summary'}
    assert client.post('/api/v1/meetings/thr-1/inputs', json={'input': action}).status_code == 202
    assert [call[3] for call in fake.calls] == [
        {'agent': 'meeting', 'input': start, 'model': 'mistralai/mistral-large'},
        {'input': action, 'model': 'mistralai/mistral-large'},
    ]


@pytest.mark.parametrize(('chosen', 'listed'), [('', ['google/gemma']), ('gone/model', ['google/gemma'])])
def test_without_a_listed_meeting_model_inputs_use_the_chat_default(monkeypatch, chosen, listed):
    """[Gradient] An empty choice, or a model the catalog no longer lists, sends no model: soev-api's default runs."""
    _meeting_model(monkeypatch, chosen, listed)
    fake = FakeSoev()
    client = _client(monkeypatch, fake)
    action = {'type': 'action', 'kind': 'summary'}
    assert client.post('/api/v1/meetings/thr-1/inputs', json={'input': action}).status_code == 202
    assert fake.calls[0][3] == {'input': action}


def test_a_meeting_read_hands_the_meeting_to_the_knowledge_sync(monkeypatch):
    """[Gradient] Every read offers the meeting to the "Vergaderingen" sync, which decides whether it is settled."""
    from open_webui.routers import meetings

    offered = []
    monkeypatch.setattr(meetings.meeting_knowledge, 'schedule_sync', lambda *args: offered.append(args))
    thread = {'status': {'state': 'idle'}, 'events': [{'type': 'meeting_state', 'payload': STATE}]}
    client = _client(monkeypatch, FakeSoev(thread=thread))
    response = client.get('/api/v1/meetings/thr-1')
    assert response.status_code == 200
    assert offered == [('u1', 'thr-1', {'status': 'idle', 'state': STATE})]


def test_deleting_a_meeting_removes_its_knowledge_document(monkeypatch):
    """[Gradient] The deleted meeting's document leaves the knowledge base; a failure there never blocks the delete."""
    from open_webui.routers import meetings

    forgotten = []

    async def forget(user_id, meeting_id):
        forgotten.append((user_id, meeting_id))
        raise RuntimeError('soev-api down')

    monkeypatch.setattr(meetings.meeting_knowledge, 'forget', forget)
    client = _client(monkeypatch, FakeSoev())
    assert client.delete('/api/v1/meetings/thr-1').status_code == 204
    assert forgotten == [('u1', 'thr-1')]
