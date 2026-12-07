"""[Claude] An assistant's own collections, which everyone who may use the assistant reads.

Its files live in `owui-assistant-<model id>`, its skill folder in the store-only `owui-assistant-skills-<model id>`
(`soev/assistant_skills.py`). Both are owned by the assistant's owner, with the readers and writers of the
assistant's access grants (projected like a knowledge base's), and kept in step with the assistant: saving it
republishes their access, narrowing it narrows them before the change commits, deleting it deletes them. A turn reads
them as the user, so a shared assistant's files and skills reach every user it is shared with.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote
from uuid import uuid4

from open_webui import config
from open_webui.models.files import Files
from open_webui.models.models import ModelModel, Models
from open_webui.soev import acting, identity, ingest, knowledge_sharing, projection
from open_webui.soev.client import SoevApiError, SoevClient
from open_webui.soev.principal_refs import collection_access, person_ref

log = logging.getLogger(__name__)


def file_ids(meta: dict | None) -> list[str]:
    """The explicit file entries of a model's knowledge, in order; knowledge bases and notes are not files."""
    knowledge = (meta or {}).get('knowledge')
    return list(
        dict.fromkeys(
            entry['id']
            for entry in (knowledge if isinstance(knowledge, list) else [])
            if isinstance(entry, dict)
            and entry.get('type') == 'file'
            and isinstance(entry.get('id'), str)
            and entry['id']
        )
    )


async def access(model: ModelModel, owner: str) -> dict:
    """The collection's access: the assistant's grants, with its owner reading and writing."""
    grants = knowledge_sharing.grant_dicts(model.access_grants)
    visibility, readers, writers = projection.access_of(grants, service_principal=config.SOEV_API_SERVICE_PRINCIPAL)
    return await collection_access(
        {
            'visibility': visibility,
            'principals': sorted(set(readers) | {owner}),
            'writers': sorted(set(writers) | {owner}),
        }
    )


def _path(key: str) -> str:
    return '/v1/collections/' + quote(key, safe='')


@dataclass(frozen=True)
class AssistantCollection:
    """One of an assistant's two collections. `kept` names the documents a planned assistant keeps, so narrowing
    deletes the others and the whole collection once nothing is kept; None leaves the documents to their own routes
    and deletes the collection only with the assistant."""

    key: Callable[[str], str]
    name: str
    tag: str
    # Fixed at creation; also what tells the two apart, since `owui-assistant-skills-x` is a valid files key of an
    # assistant called `skills-x`.
    chunking: str | None
    kept: Callable[[object], set[str]] | None

    def owns(self, collection: dict) -> bool:
        return (collection.get('chunking') == 'none') == (self.chunking == 'none')


FILES = AssistantCollection(
    key=ingest.assistant_collection_key,
    name='Assistant files',
    tag='assistant-files',
    chunking=None,
    kept=lambda planned: set(file_ids(planned.meta.model_dump())),
)
SKILLS = AssistantCollection(
    key=ingest.assistant_skills_collection_key,
    name='Assistant skills',
    tag='assistant-skills',
    chunking='none',
    kept=None,
)


async def ensure_collection(model: ModelModel, client: SoevClient, *, kind: AssistantCollection = FILES) -> str:
    """Create the assistant's collection, or republish its access when it exists. Its idempotency keys are fresh
    per call: a collection deleted with its assistant's last file is created again later under the same key."""
    key = kind.key(model.id)
    owner = f'owui:user:{model.user_id}'
    body = await access(model, owner)
    try:
        collection = await client.get(_path(key), as_user=owner)
    except SoevApiError as error:
        if error.status != 404:
            raise
        await client.send(
            'POST',
            '/v1/collections',
            {
                'key': key,
                'name': kind.name,
                'tags': [kind.tag],
                **({'chunking': kind.chunking} if kind.chunking else {}),
                **body,
            },
            as_user=owner,
            idempotency_key=f'kb:{key}:{uuid4()}',
        )
        return key
    if not kind.owns(collection):
        raise SoevApiError(409, 'collection_conflict', 'The key belongs to another assistant collection')
    await client.send('PUT', _path(key) + '/access', body, as_user=owner, idempotency_key=f'{key}:access:{uuid4()}')
    return key


async def existing(
    model_id: str, *, client: SoevClient | None = None, kind: AssistantCollection = FILES
) -> dict | None:
    """The assistant's collection read as the requester, or None when there is none (or the key holds the other
    kind, which belongs to another assistant)."""
    client = client if client is not None else identity.build_client()
    try:
        collection = await client.get(_path(kind.key(model_id)), as_user=acting.requester_ref())
    except SoevApiError as error:
        if error.status == 404:
            return None
        raise
    return collection if kind.owns(collection) else None


async def _owned(collection: dict) -> None:
    requester = acting.requester_ref()
    if requester is None or collection['created_by'] != await person_ref(requester.removeprefix('owui:user:')):
        raise PermissionError('Assistant collection requires its owner request')


async def _delete_collection(model_id: str, client: SoevClient, *, kind: AssistantCollection = FILES) -> None:
    """Delete the collection of an assistant that is gone (or, for files, has none left), as the owner the
    collection names."""
    collection = await existing(model_id, client=client, kind=kind)
    if collection is None:
        return
    await _owned(collection)
    key = collection['key']
    await client.send(
        'DELETE',
        _path(key),
        None,
        as_user=acting.requester_ref(),
        idempotency_key=f'assistant-delete:{key}:{uuid4()}',
    )


async def sync(model_id: str, *, client: SoevClient | None = None) -> bool:
    """Bring the assistant's collection in step with the assistant: its access, its owner's files submitted where
    they are missing and every other document deleted. The collection of an assistant that is gone or has no such
    files is deleted. True while a file still ingests elsewhere and waits for another sync."""
    client = client if client is not None else identity.build_client()
    model = await Models.get_model_by_id(model_id)
    if model is not None:
        acting.require_owner(model.user_id)
    ids = file_ids(model.meta.model_dump() if model is not None and model.meta else None)
    # [Gradient] Only the owner's own files: an assistant never shares, nor touches the record of, a file someone
    # else owns (another's file reaches an assistant through a knowledge base, whose access is checked live).
    files = [file for file in await Files.get_files_by_ids(ids) if file.user_id == model.user_id] if ids else []
    if not files:
        await _delete_collection(model_id, client)
        return False
    key = await ensure_collection(model, client)
    documents = {
        document['source_id']
        async for document in client.pages(_path(key) + '/documents', as_user=acting.requester_ref())
    }
    owner = f'owui:user:{model.user_id}'
    for stale in sorted(documents - {file.id for file in files}):
        await client.send(
            'DELETE',
            f'{_path(key)}/documents/{quote(stale, safe="")}',
            None,
            as_user=owner,
            idempotency_key=f'assistant-file-delete:{key}:{stale}:{uuid4()}',
        )
    waiting = False
    for file in files:
        meta = file.meta or {}
        job = meta.get('soev_job')
        if job is not None:
            # [Claude] One File row holds one job: one landing elsewhere is waited for, one landing here is enough.
            waiting = waiting or job.get('collection_key') != key
            continue
        from open_webui.soev import copy_state

        if (
            file.id in documents
            or copy_state.outcome(file, key).get('status') == 'failed'
            or (meta.get('status') == 'failed' and meta.get('soev_collection_key') == key)
        ):
            continue
        try:
            await ingest.submit(file, collection_key=key, user_id=model.user_id, client=client)
        except ingest.IngestBusy:
            waiting = True
        except (OSError, SoevApiError) as error:
            await copy_state.record(
                file, key, 'failed', error=error.code if isinstance(error, SoevApiError) else 'upload_failed'
            )
            log.warning('Assistant file %s of %s not submitted (%s)', file.id, model_id, type(error).__name__)
    return waiting


async def narrow(
    model_id: str, planned, *, client: SoevClient | None = None, kind: AssistantCollection = FILES
) -> None:
    """Before an owner's change commits: take away the readers, writers and documents `planned` no longer has, or
    the whole collection when the assistant goes or keeps nothing. Never widens."""
    client = client if client is not None else identity.build_client()
    collection = await existing(model_id, client=client, kind=kind)
    if collection is None:
        return
    await _owned(collection)
    kept = kind.kept(planned) if planned is not None and kind.kept is not None else None
    if planned is None or kept == set():
        await _delete_collection(model_id, client, kind=kind)
        return
    wanted = await access(planned, acting.requester_ref())
    body = {
        'visibility': 'restricted',
        'principals': sorted(set(collection['principals']) & set(wanted['principals'])),
        'writers': sorted(set(collection['writers']) & set(wanted['writers'])),
    }
    key = collection['key']
    if any(body[field] != sorted(collection[field]) for field in ('principals', 'writers')):
        await client.send(
            'PUT',
            _path(key) + '/access',
            body,
            as_user=acting.requester_ref(),
            idempotency_key=f'{key}:access:{uuid4()}',
        )
    if kept is None:
        return
    documents = {d['source_id'] async for d in client.pages(_path(key) + '/documents', as_user=acting.requester_ref())}
    for file_id in sorted(documents - kept):
        await delete_document(model_id, file_id, client=client)


async def delete_document(model_id: str, file_id: str, *, client: SoevClient | None = None) -> None:
    """Delete one file from the assistant's collection with the requester's own authority."""
    client = client if client is not None else identity.build_client()
    key = ingest.assistant_collection_key(model_id)
    try:
        await client.send(
            'DELETE',
            f'{_path(key)}/documents/{quote(file_id, safe="")}',
            None,
            as_user=acting.requester_ref(),
            idempotency_key=f'assistant-file-delete:{key}:{file_id}:{uuid4()}',
        )
    except SoevApiError as error:
        # A file not ingested there yet, or a collection not created yet, leaves nothing to delete.
        if error.status != 404:
            raise
