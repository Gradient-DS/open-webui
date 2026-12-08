"""[Gradient] An assistant's skill folder: a store-only collection on the platform, one document per file.

The collection is `owui-assistant-skills-<model id>` (`chunking: none`), created, shared, narrowed and deleted with
the assistant by `soev/assistant_files.py` (`SKILLS`). A file's place in the folder is its document's `path` (the
folder part) and `filename`; its source id is an opaque digest of that relative path, since the platform takes no `/`
in a source id and re-saving a path must replace the same document. SKILL.md is
generated from the assistant and written here on each save, so the folder is complete on its own; soev.json exists
only in an export. Open WebUI keeps none of the bytes. Every platform request the folder makes is in this module.
"""

import asyncio
import hashlib
import json
import logging
import posixpath
import time
from collections.abc import AsyncIterator, Callable
from typing import BinaryIO
from urllib.parse import quote
from uuid import uuid4

from open_webui.models.models import ModelModel, Models
from open_webui.soev import acting, assistant_files, identity, knowledge_sharing
from open_webui.soev.client import SoevApiError, SoevClient, StoreTransferError
from open_webui.utils.assistant_skill_bundles import (
    MAX_COMPRESSED,
    SETTINGS,
    SKILL_MD,
    check_folder,
    portable_settings,
    skill_description,
    skill_md,
    skill_name,
    zip_bundle,
)
from open_webui.utils.content_types import content_type_for

log = logging.getLogger(__name__)

KIND = assistant_files.SKILLS
# How long a request waits for the platform to publish a stored file before it answers "processing".
SETTLE_SECONDS = 30
_FAILED = {'COMPLETED_WITH_ERRORS', 'FAILED', 'CANCELLED', 'EXPIRED'}
_CHUNK = 64 * 1024


class SkillFileRefused(Exception):
    """The platform did not store or delete a skill file."""


def key(model_id: str) -> str:
    return KIND.key(model_id)


def _collection(model_id: str) -> str:
    return '/v1/collections/' + quote(key(model_id), safe='')


def source_id(path: str) -> str:
    """The opaque, stable source id of the document at a folder-relative path."""
    return 'skill-' + hashlib.sha256(path.encode()).hexdigest()


def _relative(document: dict) -> str:
    return posixpath.join(document.get('path') or '', document['filename'])


def _document(model_id: str, document_id: str) -> str:
    return f'{_collection(model_id)}/documents/{quote(document_id, safe="")}'


def _workspace(model: ModelModel) -> bool:
    return (model.meta.model_dump().get('capabilities') or {}).get('workspace') is True


async def _settled(client: SoevClient, job_id: str, as_user: str) -> str:
    """'stored' once the job succeeded, 'processing' while it still runs after SETTLE_SECONDS."""
    deadline, delay = time.monotonic() + SETTLE_SECONDS, 0.25
    while True:
        job = await client.get(f'/v1/jobs/{quote(job_id, safe="")}', as_user=as_user, cache=False)
        if job['status'] == 'SUCCEEDED':
            return 'stored'
        if job['status'] in _FAILED:
            raise SkillFileRefused(job['status'])
        if time.monotonic() >= deadline:
            return 'processing'
        await asyncio.sleep(delay)
        delay = min(delay * 2, 2.0)


async def _upload(
    client: SoevClient,
    model_id: str,
    path: str,
    chunks: Callable[[], AsyncIterator[bytes]],
    *,
    size: int,
    sha256: str,
    content_type: str,
) -> str:
    """One file as one ingest job: declare, PUT the bytes to the write-once transfer URL, commit, wait."""
    as_user = acting.requester_ref()
    document = {
        'source_id': source_id(path),
        'filename': posixpath.basename(path),
        'title': path,
        'content_type': content_type,
        'size': size,
        'sha256': sha256,
    }
    if folder := posixpath.dirname(path):
        document['path'] = folder
    body = {'collection_key': key(model_id), 'documents': [document]}
    job_key = f'skill-file:{uuid4()}'
    response = await client.send('POST', '/v1/jobs', body, as_user=as_user, idempotency_key=job_key)
    job_id = response['job_id']
    for refresh in range(2):
        if response['status'] != 'AWAITING_UPLOAD':
            break
        uploads = response.get('uploads')
        if not isinstance(uploads, list) or len(uploads) != 1 or uploads[0].get('source_id') != document['source_id']:
            raise SoevApiError(502, 'upload_declaration_invalid', 'Invalid upload declaration')
        try:
            await client.put_transfer(uploads[0], chunks, size=size, sha256=sha256)
            break
        except StoreTransferError as error:
            # An expired transfer URL: the replayed create signs a fresh one for the same job.
            if error.status != 403 or refresh:
                raise
            response = await client.send('POST', '/v1/jobs', body, as_user=as_user, idempotency_key=job_key)
            if response['job_id'] != job_id:
                raise SoevApiError(502, 'upload_declaration_invalid', 'Invalid upload declaration') from None
    await client.send(
        'POST', f'/v1/jobs/{quote(job_id, safe="")}/commit', None, as_user=as_user, idempotency_key=f'{job_key}:commit'
    )
    return await _settled(client, job_id, as_user)


async def _write_instructions(model: ModelModel, client: SoevClient) -> None:
    """Write SKILL.md from the assistant, unless the stored one already says the same."""
    body = skill_md(model).encode()
    digest = hashlib.sha256(body).hexdigest()
    try:
        stored = await client.get(_document(model.id, source_id(SKILL_MD)), as_user=acting.requester_ref())
    except SoevApiError as error:
        if error.status != 404:
            raise
        stored = None
    if stored is not None and stored.get('sha256') == digest:
        return

    async def chunks() -> AsyncIterator[bytes]:
        yield body

    await _upload(
        client, model.id, SKILL_MD, chunks, size=len(body), sha256=digest, content_type='text/markdown; charset=utf-8'
    )


async def _documents(model_id: str, client: SoevClient) -> list[dict] | None:
    """The folder's documents as the requester reads them, None when the assistant has no skill folder."""
    collection = await assistant_files.existing(model_id, client=client, kind=KIND)
    if collection is None:
        return None
    return [
        document
        async for document in client.pages(_collection(model_id) + '/documents', as_user=acting.requester_ref())
    ]


def _user_files(documents: list[dict] | None) -> list[dict]:
    """The folder's own files as {path, size, source_id}; SKILL.md at the root is the assistant's, not one of them."""
    return sorted(
        (
            {'path': _relative(document), 'size': document.get('byte_size') or 0, 'source_id': document['source_id']}
            for document in documents or []
            if _relative(document) != SKILL_MD
        ),
        key=lambda file: file['path'],
    )


async def files(model_id: str, *, client: SoevClient | None = None) -> list[dict]:
    """The folder's own files as {path, size}, read as the requester."""
    client = client if client is not None else identity.build_client()
    return [{'path': file['path'], 'size': file['size']} for file in _user_files(await _documents(model_id, client))]


async def put_file(
    model: ModelModel,
    path: str,
    source: BinaryIO,
    *,
    size: int,
    sha256: str,
    content_type: str | None,
    client: SoevClient | None = None,
) -> str:
    """Store one file at `path`, replacing what is there, as the owner. The folder is created first when the
    assistant has none yet. Answers 'stored' or 'processing'."""
    acting.require_owner(model.user_id)
    client = client if client is not None else identity.build_client()
    documents = await _documents(model.id, client)
    current = [file for file in _user_files(documents) if file['path'] != path]
    check_folder([(file['path'], file['size']) for file in current] + [(path, size)])
    if documents is None:
        await assistant_files.ensure_collection(model, client, kind=KIND)
        await _write_instructions(model, client)

    async def chunks() -> AsyncIterator[bytes]:
        await asyncio.to_thread(source.seek, 0)
        while chunk := await asyncio.to_thread(source.read, _CHUNK):
            yield chunk

    return await _upload(
        client,
        model.id,
        path,
        chunks,
        size=size,
        sha256=sha256,
        content_type=content_type_for(posixpath.basename(path), content_type),
    )


async def delete_file(model: ModelModel, path: str, *, client: SoevClient | None = None) -> None:
    """Delete one file as the owner; a path the folder does not hold leaves nothing to delete."""
    acting.require_owner(model.user_id)
    client = client if client is not None else identity.build_client()
    if await assistant_files.existing(model.id, client=client, kind=KIND) is None:
        return
    as_user = acting.requester_ref()
    try:
        response = await client.send(
            'DELETE',
            _document(model.id, source_id(path)),
            None,
            as_user=as_user,
            idempotency_key=f'skill-delete:{uuid4()}',
        )
    except SoevApiError as error:
        if error.status != 404:
            raise
        return
    await _settled(client, response['job_id'], as_user)


async def _original(client: SoevClient, model_id: str, document_id: str, limit: int) -> bytes:
    body = bytearray()
    async with client.stream_response(
        _document(model_id, document_id) + '/original', as_user=acting.requester_ref()
    ) as response:
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > limit:
                raise ValueError('size')
    return bytes(body)


async def bundle(model: ModelModel, *, client: SoevClient | None = None) -> bytes:
    """The assistant as a `.skill` zip for whoever may use it: SKILL.md and soev.json from the assistant as it is
    now, and every file of its folder read as the requester."""
    client = client if client is not None else identity.build_client()
    entries = [
        (SKILL_MD, skill_md(model).encode()),
        (SETTINGS, json.dumps(portable_settings(model), ensure_ascii=False).encode()),
    ]
    folder = _user_files(await _documents(model.id, client))
    check_folder([(file['path'], file['size']) for file in folder])
    read = 0
    for file in folder:
        body = await _original(client, model.id, file['source_id'], MAX_COMPRESSED - read)
        read += len(body)
        entries.append((file['path'], body))
    return zip_bundle(entries)


async def sync(model_id: str, *, client: SoevClient | None = None) -> None:
    """After an owner's save: an assistant with Workspace on, or with a folder already, gets its folder created or
    its access republished, and its SKILL.md rewritten when the assistant changed it."""
    client = client if client is not None else identity.build_client()
    model = await Models.get_model_by_id(model_id)
    if model is None or not model.base_model_id:
        await assistant_files._delete_collection(model_id, client, kind=KIND)
        return
    acting.require_owner(model.user_id)
    if not _workspace(model) and await assistant_files.existing(model_id, client=client, kind=KIND) is None:
        return
    await assistant_files.ensure_collection(model, client, kind=KIND)
    await _write_instructions(model, client)


async def refresh_instructions(model_id: str, *, client: SoevClient | None = None) -> None:
    """After a writer's save: rewrite SKILL.md, as the writer, when the assistant has a folder. Its access and
    existence stay the owner's."""
    client = client if client is not None else identity.build_client()
    model = await Models.get_model_by_id(model_id)
    if model is None or not model.base_model_id:
        return
    if await assistant_files.existing(model_id, client=client, kind=KIND) is None:
        return
    await _write_instructions(model, client)


async def narrow(model_id: str, planned, *, client: SoevClient | None = None) -> None:
    await assistant_files.narrow(model_id, planned, client=client, kind=KIND)


async def remote_cleanup_needed(model_id: str) -> bool:
    return await knowledge_sharing.remote_cleanup_needed(key(model_id))


async def selection(model: ModelModel, *, client: SoevClient, as_user: str) -> dict | None:
    """The turn's `input.skills` entry for the assistant, when the user may read its folder; None without one."""
    try:
        collection = await client.get(_collection(model.id), as_user=as_user)
    except SoevApiError as error:
        if error.status == 404:
            return None
        raise
    if not KIND.owns(collection):
        return None
    try:
        description = skill_description(model.name, model.meta.model_dump().get('description'))
    except ValueError:
        log.warning('Assistant skill folder has no valid description: assistant=%s', model.id)
        return None
    return {'key': collection['key'], 'name': skill_name(model.name), 'description': description}
