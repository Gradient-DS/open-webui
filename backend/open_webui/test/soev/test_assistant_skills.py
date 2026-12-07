"""An assistant's skill folder is a store-only platform collection that follows the assistant."""

import hashlib
import io
import json
import zipfile
from contextlib import asynccontextmanager
from contextvars import ContextVar
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import unquote

import pytest
from fastapi import HTTPException
from open_webui.models.models import ModelForm, ModelMeta, ModelModel, ModelParams
from open_webui.soev import acting, assistant_files, assistant_sharing, assistant_skills, ingest
from open_webui.soev.client import SoevApiError
from open_webui.utils import assistant_skill_bundles as bundles

KEY = ingest.assistant_skills_collection_key('helper')
SOURCE = assistant_skills.source_id
OWNER = 'platform:user:00000000-0000-4000-8000-00000000b0b0'


def assistant(*, workspace: bool = True, description: str | None = 'Checks invented contracts') -> ModelModel:
    """Bob's assistant `helper`."""
    return ModelModel(
        id='helper',
        user_id='bob',
        base_model_id='llm',
        name='Contract Checker',
        params=ModelParams(system='Read the contract twice.'),
        meta=ModelMeta(description=description, capabilities={'workspace': workspace}),
        access_grants=[],
        is_active=True,
        updated_at=1,
        created_at=1,
    )


class Platform:
    """A recording stand-in for the platform requests the skill folder makes."""

    def __init__(self):
        self.collections: dict[str, dict] = {}
        self.documents: dict[tuple[str, str], dict] = {}
        self.jobs: dict[str, dict] = {}
        self.calls: list[tuple[str, str, str | None]] = []
        self.created: list[dict] = []
        self.declared: list[dict] = []

    @staticmethod
    def _parts(path: str) -> list[str]:
        return [unquote(part) for part in path.strip('/').split('/')]

    async def get(self, path, *, as_user=None, params=None, cache=True):
        self.calls.append(('GET', path, as_user))
        parts = self._parts(path)
        if parts[:2] == ['v1', 'jobs']:
            return {'job_id': parts[2], 'status': self.jobs[parts[2]]['status']}
        if parts[2] not in self.collections:
            raise SoevApiError(404, 'collection_not_found', 'missing')
        if len(parts) == 3:
            return self.collections[parts[2]]
        document = self.documents.get((parts[2], parts[4]))
        if document is None:
            raise SoevApiError(404, 'document_not_found', 'missing')
        return document

    async def pages(self, path, *, as_user=None, params=None):
        self.calls.append(('LIST', path, as_user))
        key = self._parts(path)[2]
        for (collection, _), document in sorted(self.documents.items()):
            if collection == key:
                yield document

    def _job(self, status='SUCCEEDED', **fields):
        job_id = f'job-{len(self.jobs) + 1}'
        self.jobs[job_id] = {'status': status, **fields}
        return job_id

    async def send(self, method, path, body, *, as_user=None, idempotency_key):
        self.calls.append((method, path, as_user))
        parts = self._parts(path)
        if (method, parts) == ('POST', ['v1', 'collections']):
            self.created.append(body)
            self.collections[body['key']] = {
                'key': body['key'],
                'chunking': body.get('chunking', 'auto'),
                'created_by': OWNER,
                'principals': body['principals'],
                'writers': body['writers'],
            }
            return self.collections[body['key']]
        if (method, parts) == ('POST', ['v1', 'jobs']):
            document = body['documents'][0]
            self.declared.append(document)
            job_id = self._job('AWAITING_UPLOAD', collection=body['collection_key'], document=document)
            return {
                'job_id': job_id,
                'status': 'AWAITING_UPLOAD',
                'uploads': [{'source_id': document['source_id'], 'url': f'https://store.invalid/{job_id}'}],
            }
        if method == 'POST' and parts[-1] == 'commit':
            job = self.jobs[parts[2]]
            document = job['document']
            assert hashlib.sha256(job['body']).hexdigest() == document['sha256']
            self.documents[job['collection'], document['source_id']] = {
                'source_id': document['source_id'],
                'path': document.get('path'),
                'filename': document['filename'],
                'byte_size': document['size'],
                'sha256': document['sha256'],
                'body': job['body'],
            }
            job['status'] = 'SUCCEEDED'
            return {'job_id': parts[2], 'status': 'QUEUED'}
        if method == 'PUT' and parts[-1] == 'access':
            self.collections[parts[2]].update(principals=body['principals'], writers=body['writers'])
            return {'job_id': self._job()}
        if method == 'DELETE' and len(parts) == 3:
            self.collections.pop(parts[2])
            self.documents = {pair: row for pair, row in self.documents.items() if pair[0] != parts[2]}
            return {'job_id': self._job()}
        if method == 'DELETE' and len(parts) == 5:
            if self.documents.pop((parts[2], parts[4]), None) is None:
                raise SoevApiError(404, 'document_not_found', 'missing')
            return {'job_id': self._job()}
        raise AssertionError(f'unexpected {method} {path}')

    async def put_transfer(self, upload, chunks, *, size, sha256):
        job_id = upload['url'].rsplit('/', 1)[1]
        self.jobs[job_id]['body'] = b''.join([chunk async for chunk in chunks()])
        assert len(self.jobs[job_id]['body']) == size

    @asynccontextmanager
    async def stream_response(self, path, *, as_user=None):
        self.calls.append(('ORIGINAL', path, as_user))
        parts = self._parts(path)
        body = self.documents[parts[2], parts[4]]['body']

        async def aiter_bytes():
            yield body

        yield SimpleNamespace(aiter_bytes=aiter_bytes)


@pytest.fixture
def platform(monkeypatch):
    stub = Platform()
    state = SimpleNamespace(model=assistant())
    monkeypatch.setattr(acting, '_requester_ref', ContextVar('test_requester', default='owui:user:bob'))

    async def access(model, owner):
        return {'visibility': 'restricted', 'principals': [OWNER, 'platform:group:readers'], 'writers': [OWNER]}

    async def person_ref(user_id):
        return OWNER if user_id == 'bob' else f'platform:user:{user_id}'

    async def get_model(model_id):
        return state.model if state.model is not None and state.model.id == model_id else None

    monkeypatch.setattr(assistant_files, 'access', access)
    monkeypatch.setattr(assistant_files, 'person_ref', person_ref)
    monkeypatch.setattr(assistant_skills.Models, 'get_model_by_id', get_model)
    monkeypatch.setattr(assistant_skills.identity, 'build_client', lambda: stub)
    monkeypatch.setattr(assistant_files.identity, 'build_client', lambda: stub)
    stub.state = state
    return stub


def source(body: bytes) -> tuple[io.BytesIO, dict]:
    return io.BytesIO(body), {'size': len(body), 'sha256': hashlib.sha256(body).hexdigest()}


def test_a_source_id_is_opaque_and_stable_per_path():
    assert '/' not in SOURCE('scripts/run.py')
    assert SOURCE('scripts/run.py') == SOURCE('scripts/run.py') != SOURCE('scripts/Run.py')


@pytest.mark.parametrize('path', ['run.py', 'scripts/run.py', 'references/deep/notes.md', 'scripts/SKILL.md'])
def test_a_relative_path_is_a_valid_skill_file_path(path):
    bundles.validate_path(path)


@pytest.mark.parametrize(
    'path',
    ['', '/run.py', 'a//b', './run.py', '../run.py', 'a/../b', 'a\\b', 'c:run.py', 'a\x00b', 'SKILL.md', 'skill.MD']
    + ['soev.json', 'x' * 256],
)
def test_a_path_outside_the_folder_or_a_reserved_root_name_is_refused(path):
    with pytest.raises(ValueError, match='path'):
        bundles.validate_path(path)


def test_the_folder_limits_mirror_the_host_and_refuse_case_collisions():
    bundles.check_folder([('a.txt', 1), ('b.txt', 1)])
    with pytest.raises(ValueError, match='path'):
        bundles.check_folder([('Notes.md', 1), ('notes.md', 1)])
    with pytest.raises(ValueError, match='count'):
        bundles.check_folder([(f'f{index}.txt', 1) for index in range(499)])
    with pytest.raises(ValueError, match='size'):
        bundles.check_folder([('big.bin', bundles.MAX_COMPRESSED + 1)])


def test_skill_md_is_generated_from_the_assistant():
    text = bundles.skill_md(assistant())
    assert text.startswith('---\nname: contract-checker\ndescription: Checks invented contracts\n---\n')
    assert text.endswith('Read the contract twice.')
    assert 'description: Contract Checker' in bundles.skill_md(assistant(description=None))
    with pytest.raises(ValueError, match='description'):
        bundles.skill_md(assistant(description='x' * 1025))


@pytest.mark.asyncio
async def test_the_first_file_creates_a_store_only_folder_with_skill_md_then_stores_the_file_by_its_path(platform):
    body, declared = source(b'print("invented")\n')
    status = await assistant_skills.put_file(
        platform.state.model, 'scripts/run.py', body, content_type='text/x-python', **declared
    )
    assert status == 'stored'
    assert platform.created == [
        {
            'key': KEY,
            'name': 'Assistant skills',
            'tags': ['assistant-skills'],
            'chunking': 'none',
            'visibility': 'restricted',
            'principals': [OWNER, 'platform:group:readers'],
            'writers': [OWNER],
        }
    ]
    instructions, script = platform.declared
    assert instructions['source_id'] == SOURCE('SKILL.md') and instructions['filename'] == 'SKILL.md'
    assert 'path' not in instructions
    assert script == {
        'source_id': SOURCE('scripts/run.py'),
        'filename': 'run.py',
        'title': 'scripts/run.py',
        'content_type': 'text/x-python',
        'size': declared['size'],
        'sha256': declared['sha256'],
        'path': 'scripts',
    }
    assert {call[2] for call in platform.calls} == {'owui:user:bob'}
    assert await assistant_skills.files('helper') == [{'path': 'scripts/run.py', 'size': declared['size']}]


@pytest.mark.asyncio
async def test_only_the_owner_writes_the_folder(platform, monkeypatch):
    monkeypatch.setattr(acting, '_requester_ref', ContextVar('test_requester', default='owui:user:carol'))
    body, declared = source(b'invented')
    with pytest.raises(PermissionError):
        await assistant_skills.put_file(platform.state.model, 'notes.md', body, content_type=None, **declared)
    with pytest.raises(PermissionError):
        await assistant_skills.delete_file(platform.state.model, 'notes.md')
    assert platform.calls == []


@pytest.mark.asyncio
async def test_a_file_that_would_break_the_folder_limits_is_refused_before_any_write(platform):
    body, declared = source(b'first')
    await assistant_skills.put_file(platform.state.model, 'Notes.md', body, content_type=None, **declared)
    platform.calls.clear()
    with pytest.raises(ValueError, match='path'):
        await assistant_skills.put_file(platform.state.model, 'notes.md', body, content_type=None, **declared)
    assert [call[0] for call in platform.calls] == ['GET', 'LIST']


@pytest.mark.asyncio
async def test_a_replaced_file_keeps_one_document_and_a_deleted_one_is_gone(platform):
    for text in (b'one', b'two'):
        body, declared = source(text)
        await assistant_skills.put_file(platform.state.model, 'notes.md', body, content_type=None, **declared)
    assert platform.documents[KEY, SOURCE('notes.md')]['body'] == b'two'
    await assistant_skills.delete_file(platform.state.model, 'notes.md')
    await assistant_skills.delete_file(platform.state.model, 'notes.md')
    assert await assistant_skills.files('helper') == []
    assert (KEY, SOURCE('SKILL.md')) in platform.documents


@pytest.mark.asyncio
async def test_a_save_rewrites_skill_md_only_when_the_assistant_changed_it(platform):
    await assistant_skills.sync('helper')
    first = platform.documents[KEY, SOURCE('SKILL.md')]['body']
    platform.declared.clear()
    await assistant_skills.sync('helper')
    assert platform.declared == []
    platform.state.model = platform.state.model.model_copy(update={'params': ModelParams(system='Read it once.')})
    await assistant_skills.sync('helper')
    assert [document['filename'] for document in platform.declared] == ['SKILL.md']
    assert platform.documents[KEY, SOURCE('SKILL.md')]['body'] != first


@pytest.mark.asyncio
async def test_an_assistant_without_workspace_or_folder_gets_no_collection(platform):
    platform.state.model = assistant(workspace=False)
    await assistant_skills.sync('helper')
    assert platform.collections == {}
    await assistant_skills.refresh_instructions('helper')
    assert platform.collections == {}


@pytest.mark.asyncio
async def test_deleting_the_assistant_deletes_its_folder_and_narrowing_keeps_its_files(platform):
    body, declared = source(b'invented')
    await assistant_skills.put_file(platform.state.model, 'notes.md', body, content_type=None, **declared)
    planned = SimpleNamespace(id='helper', user_id='bob', meta=ModelMeta(), access_grants=[])
    await assistant_skills.narrow('helper', planned)
    assert (KEY, SOURCE('notes.md')) in platform.documents
    await assistant_skills.narrow('helper', None)
    assert KEY not in platform.collections


@pytest.mark.asyncio
async def test_a_files_collection_under_the_same_key_is_never_taken_for_the_folder(platform):
    # An assistant called `skills-helper` owns `owui-assistant-skills-helper` as its files collection.
    assert ingest.assistant_collection_key('skills-helper') == KEY
    platform.collections[KEY] = {'key': KEY, 'chunking': 'auto', 'created_by': OWNER, 'principals': [], 'writers': []}
    platform.documents[KEY, 'private'] = {'source_id': 'private', 'filename': 'a.txt', 'byte_size': 3, 'body': b'abc'}
    assert await assistant_skills.files('helper') == []
    assert await assistant_skills.selection(platform.state.model, client=platform, as_user='owui:user:bob') is None
    await assistant_skills.narrow('helper', None)
    assert KEY in platform.collections
    body, declared = source(b'invented')
    with pytest.raises(SoevApiError) as refused:
        await assistant_skills.put_file(platform.state.model, 'notes.md', body, content_type=None, **declared)
    assert refused.value.code == 'collection_conflict'
    assert platform.declared == []


@pytest.mark.asyncio
async def test_the_export_is_the_assistant_now_and_every_file_read_as_the_requester(platform):
    body, declared = source(b'invented reference')
    await assistant_skills.put_file(platform.state.model, 'references/a.md', body, content_type=None, **declared)
    platform.state.model = platform.state.model.model_copy(update={'params': ModelParams(system='Changed.')})
    with zipfile.ZipFile(io.BytesIO(await assistant_skills.bundle(platform.state.model))) as archive:
        assert archive.namelist() == ['SKILL.md', 'soev.json', 'references/a.md']
        assert archive.read('SKILL.md').decode().endswith('Changed.')
        assert json.loads(archive.read('soev.json'))['name'] == 'Contract Checker'
        assert archive.read('references/a.md') == b'invented reference'
    originals = [call for call in platform.calls if call[0] == 'ORIGINAL']
    assert originals == [
        ('ORIGINAL', f'/v1/collections/{KEY}/documents/{SOURCE("references/a.md")}/original', 'owui:user:bob')
    ]


@pytest.mark.asyncio
async def test_a_turn_names_the_folder_by_its_key_only_when_the_user_reads_it(platform):
    assert await assistant_skills.selection(platform.state.model, client=platform, as_user='owui:user:dana') is None
    await assistant_skills.sync('helper')
    assert await assistant_skills.selection(platform.state.model, client=platform, as_user='owui:user:dana') == {
        'key': KEY,
        'name': 'contract-checker',
        'description': 'Checks invented contracts',
    }


def form(description: str | None = 'Checks invented contracts') -> ModelForm:
    return ModelForm(
        id='helper',
        base_model_id='llm',
        name='Contract Checker',
        meta=ModelMeta(description=description),
        params=ModelParams(system='Read the contract twice.'),
    )


def test_a_description_skill_md_cannot_hold_is_refused_before_the_save(monkeypatch):
    monkeypatch.setattr(assistant_sharing, 'configured', lambda: True)
    with pytest.raises(HTTPException) as refused:
        assistant_sharing.change('bob', 'helper', form('x' * 1025))
    assert refused.value.status_code == 400


@pytest.mark.asyncio
async def test_a_writers_save_rewrites_skill_md_after_it_commits(monkeypatch):
    refresh = AsyncMock()
    monkeypatch.setattr(assistant_sharing, 'configured', lambda: True)
    monkeypatch.setattr(assistant_sharing.assistant_skills, 'refresh_instructions', refresh)
    async with assistant_sharing.change('carol', 'helper', form(), before=assistant()):
        refresh.assert_not_awaited()
    refresh.assert_awaited_once_with('helper')
    with pytest.raises(RuntimeError):
        async with assistant_sharing.change('carol', 'helper', form(), before=assistant()):
            raise RuntimeError('commit failed')
    refresh.assert_awaited_once()
