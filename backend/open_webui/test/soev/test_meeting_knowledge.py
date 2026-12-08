"""[Gradient] Meetings kept as documents in each user's private "Vergaderingen" knowledge base."""

import asyncio
from types import SimpleNamespace

import pytest
from open_webui.soev import meeting_knowledge
from open_webui.soev.client import SoevApiError

STATE = {
    'status': 'ready',
    'title': 'Weekoverleg',
    'started_at': '2026-12-08T09:00:00Z',
    'ended_at': '2026-12-08T09:30:00Z',
    'transcript': {
        'speakers': [{'label': 'Spreker 1', 'name': 'Anna'}, {'label': 'Spreker 2', 'name': None}],
        'segments': [
            {'start': 0, 'end': 3, 'speaker': 'Spreker 1', 'raw': 'goedemorgen', 'clean': 'Goedemorgen.'},
            {'start': 3, 'end': 6, 'speaker': 'Spreker 2', 'raw': 'hoi', 'clean': 'Hoi.'},
        ],
    },
    'outputs': {
        'summary': {
            'markdown': '## Samenvatting\n\nSpreker 1 opent.\n\n## Besluiten\n\nGeen\n\n## Actiepunten\n\nGeen'
        },
        'prompts': [{'id': 'p7', 'name': 'Mail aan klant', 'prompt': 'Schrijf een mail.', 'markdown': 'Beste klant,'}],
    },
}


class FakeFiles:
    def __init__(self):
        self.rows: dict[str, SimpleNamespace] = {}

    async def get_file_by_id(self, id):
        return self.rows.get(id)

    async def insert_new_file(self, user_id, form):
        row = SimpleNamespace(id=form.id, user_id=user_id, filename=form.filename, meta=dict(form.meta))
        self.rows[form.id] = row
        return row

    async def update_file_name_by_id(self, id, name):
        row = self.rows[id]
        row.filename = name
        row.meta = {**row.meta, 'name': name}
        return row

    async def update_file_metadata_by_id(self, id, meta):
        row = self.rows[id]
        row.meta = {**row.meta, **meta}
        return row

    async def delete_file_by_id(self, id):
        return self.rows.pop(id, None) is not None


class FakeClient:
    def __init__(self, *, exists: bool = False):
        self.exists = exists
        self.calls: list[tuple] = []

    async def get(self, path, *, as_user=None, params=None):
        self.calls.append(('GET', path, as_user))
        if not self.exists:
            raise SoevApiError(404, 'collection_not_found', 'No such collection')
        return {'key': path.rsplit('/', 1)[-1]}

    async def send(self, method, path, body, *, as_user=None, idempotency_key):
        self.calls.append((method, path, as_user, body))
        if method == 'POST' and path == '/v1/collections':
            self.exists = True
        return {}


@pytest.fixture
def env(monkeypatch):
    files = FakeFiles()
    submitted: list[dict] = []

    async def submit(file, *, collection_key, user_id, text=None, client=None, attempt=1):
        submitted.append({'file': file.id, 'collection': collection_key, 'user': user_id, 'text': text})
        return 'job-1'

    async def ensure_link(ref, client):
        return None

    monkeypatch.setattr(meeting_knowledge, 'Files', files)
    monkeypatch.setattr(meeting_knowledge.ingest, 'submit', submit)
    monkeypatch.setattr(meeting_knowledge.identity, 'ensure_link', ensure_link)
    return SimpleNamespace(files=files, submitted=submitted)


def test_the_document_puts_outputs_before_the_transcript_with_speaker_names():
    filename, text = meeting_knowledge.document(STATE)
    assert filename == 'Weekoverleg.md'
    assert text.startswith('# Weekoverleg\n')
    assert text.count('## Samenvatting') == 1
    assert 'Anna opent.' in text
    assert '## Mail aan klant\n\nBeste klant,' in text
    assert text.index('## Mail aan klant') < text.index('## Transcript')
    assert '[00:00] Anna: Goedemorgen.' in text


def test_a_title_becomes_a_safe_file_name():
    filename, _ = meeting_knowledge.document({**STATE, 'title': 'Plan: Q1 / Q2?'})
    assert filename == 'Plan Q1 Q2.md'


@pytest.mark.parametrize(
    ('read', 'expected'),
    [
        ({'status': 'idle', 'state': STATE}, True),
        ({'status': 'running', 'state': STATE}, False),
        ({'status': 'idle', 'state': {**STATE, 'status': 'transcribing'}}, False),
        ({'status': 'idle', 'state': {**STATE, 'pending_action': 'summary'}}, False),
        ({'status': 'idle', 'state': {**STATE, 'transcript': {'speakers': [], 'segments': []}}}, False),
        ({'status': 'idle', 'state': None}, False),
    ],
)
def test_only_a_settled_report_is_synced(read, expected):
    assert meeting_knowledge.settled(read) is expected


@pytest.mark.asyncio
async def test_the_first_sync_creates_the_private_knowledge_base_and_the_document(env):
    client = FakeClient()
    assert await meeting_knowledge.sync('u1', 'thr-1', STATE, client) is True
    created = [call for call in client.calls if call[0] == 'POST']
    assert len(created) == 1
    body = created[0][3]
    assert (body['key'], body['name'], body['visibility']) == ('owui-meetings-u1', 'Vergaderingen', 'restricted')
    assert body['writers'] == ['owui:user:u1']
    assert 'owui:user:u1' in body['principals']
    [submitted] = env.submitted
    assert submitted['collection'] == 'owui-meetings-u1'
    assert submitted['user'] == 'u1'
    assert submitted['file'] == meeting_knowledge.file_id('u1', 'thr-1')
    assert submitted['text'] == meeting_knowledge.document(STATE)[1]


@pytest.mark.asyncio
async def test_an_unchanged_meeting_is_not_submitted_again_and_a_changed_one_replaces_its_document(env):
    client = FakeClient(exists=True)
    await meeting_knowledge.sync('u1', 'thr-1', STATE, client)
    assert await meeting_knowledge.sync('u1', 'thr-1', STATE, client) is False
    renamed = {**STATE, 'title': 'Sprintreview'}
    assert await meeting_knowledge.sync('u1', 'thr-1', renamed, client) is True
    assert [item['file'] for item in env.submitted] == [meeting_knowledge.file_id('u1', 'thr-1')] * 2
    assert env.files.rows[meeting_knowledge.file_id('u1', 'thr-1')].filename == 'Sprintreview.md'
    assert not [call for call in client.calls if call[0] == 'POST']


@pytest.mark.asyncio
async def test_a_version_still_being_ingested_is_reported_busy(env):
    client = FakeClient(exists=True)
    await meeting_knowledge.sync('u1', 'thr-1', STATE, client)
    fid = meeting_knowledge.file_id('u1', 'thr-1')
    env.files.rows[fid].meta['soev_job'] = {'job_id': 'job-1'}
    with pytest.raises(meeting_knowledge.ingest.IngestBusy):
        await meeting_knowledge.sync('u1', 'thr-1', {**STATE, 'title': 'Nieuw'}, client)
    assert len(env.submitted) == 1


@pytest.mark.asyncio
async def test_a_newer_version_is_submitted_once_the_busy_one_is_done_without_another_read(env, monkeypatch):
    """The page stops reading a settled meeting, so the summary's version must not wait for a read."""
    monkeypatch.setattr(meeting_knowledge, 'enabled', lambda: True)
    monkeypatch.setattr(meeting_knowledge.identity, 'build_client', lambda: FakeClient(exists=True))
    fid = meeting_knowledge.file_id('u1', 'thr-1')
    await meeting_knowledge.sync('u1', 'thr-1', STATE, FakeClient(exists=True))
    env.files.rows[fid].meta['soev_job'] = {'job_id': 'job-1'}
    sleeps = 0

    async def finish_the_job(seconds):
        nonlocal sleeps
        sleeps += 1
        env.files.rows[fid].meta['soev_job'] = None

    monkeypatch.setattr(meeting_knowledge, '_pause', finish_the_job)
    newer = {**STATE, 'title': 'Met samenvatting'}
    meeting_knowledge.schedule_sync('u1', 'thr-1', {'status': 'idle', 'state': newer})
    for _ in range(20):
        if 'thr-1' not in meeting_knowledge._in_flight:
            break
        await asyncio.sleep(0)
    assert sleeps == 1
    assert [item['text'] for item in env.submitted][-1] == meeting_knowledge.document(newer)[1]
    assert len(env.submitted) == 2


def test_each_user_and_meeting_has_its_own_stable_file():
    assert meeting_knowledge.file_id('u1', 'thr-1') == meeting_knowledge.file_id('u1', 'thr-1')
    assert meeting_knowledge.file_id('u1', 'thr-1') != meeting_knowledge.file_id('u2', 'thr-1')
    assert len(meeting_knowledge.collection_key('x' * 200)) <= 128


@pytest.mark.asyncio
async def test_forgetting_a_meeting_removes_its_document_and_file(env):
    client = FakeClient(exists=True)
    await meeting_knowledge.sync('u1', 'thr-1', STATE, client)
    await meeting_knowledge.forget('u1', 'thr-1', client)
    fid = meeting_knowledge.file_id('u1', 'thr-1')
    assert ('DELETE', f'/v1/collections/owui-meetings-u1/documents/{fid}', 'owui:user:u1', None) in client.calls
    assert fid not in env.files.rows
    await meeting_knowledge.forget('u1', 'thr-1', client)


def test_sync_can_be_switched_off(monkeypatch):
    monkeypatch.setenv('MEETING_KNOWLEDGE_SYNC', 'false')
    assert meeting_knowledge.enabled() is False
