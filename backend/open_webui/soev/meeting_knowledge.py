"""[Gradient] Vergadering in knowledge: every user's meetings as documents in a private knowledge base.

Each user gets one knowledge base, "Vergaderingen", with a fixed key, private to them, listed like any
other, so a chat can use their meetings. A meeting is one Markdown document in it (metadata, summary,
answers to the user's prompts, transcript), kept in step with the meeting: the meeting read that finds
its report settled submits it again when its text changed, and deleting the meeting removes it.
"""

import asyncio
import hashlib
import logging
import os
import re
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

from open_webui import config
from open_webui.models.files import FileForm, Files
from open_webui.soev import identity, ingest
from open_webui.soev.client import SoevApiError, SoevClient
from open_webui.soev.meetings import render_meeting
from open_webui.utils.features import is_feature_enabled

log = logging.getLogger(__name__)

KEY_PREFIX = 'owui-meetings-'
NAME = 'Vergaderingen'
DESCRIPTION = 'Je vergaderingen: samenvatting en transcript, vanzelf bijgewerkt.'
TAG = 'meetings'
#: The File meta key holding the checksum of the text last submitted for a meeting.
DIGEST = 'meeting_digest'

#: How often, and how long apart, a newer version waits for the one still being ingested.
BUSY_RETRIES = 60
BUSY_WAIT_S = 5.0

#: The newest settled state seen per meeting, and the meetings a background task is syncing; a read
#: while one runs only leaves its state for that task, which always submits the newest it was given.
_latest: dict[str, tuple[str, dict]] = {}
_in_flight: set[str] = set()


async def _pause(seconds: float) -> None:
    """Wait between attempts; tests replace it."""
    await asyncio.sleep(seconds)


def enabled() -> bool:
    """On unless MEETING_KNOWLEDGE_SYNC is false, and only for tenants with knowledge."""
    switched_on = os.environ.get('MEETING_KNOWLEDGE_SYNC', 'True').strip().lower() == 'true'
    return switched_on and is_feature_enabled('knowledge') and bool(config.SOEV_API_URL)


def collection_key(user_id: str) -> str:
    """The user's meetings knowledge base; soev-api keys are at most 128 characters."""
    key = KEY_PREFIX + user_id
    return key if len(key) <= 128 else KEY_PREFIX + hashlib.sha256(user_id.encode()).hexdigest()


def file_id(user_id: str, meeting_id: str) -> str:
    """One stable file per meeting, so a new version replaces the document instead of adding one."""
    return str(uuid5(NAMESPACE_URL, f'owui-meeting:{user_id}:{meeting_id}'))


def document(state: dict) -> tuple[str, str]:
    """The meeting's file name and Markdown text."""
    title, text = render_meeting(state)
    stem = ' '.join(re.sub(r'[\\/:*?"<>|]+', ' ', title).split())[:120] or 'Vergadering'
    return f'{stem}.md', text


def settled(read: dict) -> bool:
    """A meeting whose report is ready and no turn is writing to it: what it says now will stand."""
    state = read.get('state') or {}
    return (
        read.get('status') != 'running'
        and state.get('status') == 'ready'
        and not state.get('pending_action')
        and bool((state.get('transcript') or {}).get('segments'))
    )


async def ensure_collection(user_id: str, client: SoevClient) -> str:
    """The user's meetings knowledge base, created private to them on first use."""
    key = collection_key(user_id)
    ref = f'owui:user:{user_id}'
    await identity.ensure_link(ref, client)
    try:
        await client.get(f'/v1/collections/{quote(key, safe="")}', as_user=ref)
    except SoevApiError as error:
        if error.code != 'collection_not_found':
            raise
        await client.send(
            'POST',
            '/v1/collections',
            {
                'key': key,
                'name': NAME,
                'description': DESCRIPTION,
                'source_kind': 'local',
                'visibility': 'restricted',
                'principals': [config.SOEV_API_SERVICE_PRINCIPAL, ref],
                'writers': [ref],
                'tags': [TAG],
            },
            as_user=ref,
            idempotency_key=f'kb:{key}',
        )
    return key


async def sync(user_id: str, meeting_id: str, state: dict, client: SoevClient | None = None) -> bool:
    """Submit the meeting's document when its text changed; True when a version was submitted.

    Raises:
        IngestBusy: An earlier version is still being ingested; submit again once it is done.
    """
    filename, text = document(state)
    digest = hashlib.sha256(text.encode()).hexdigest()
    fid = file_id(user_id, meeting_id)
    current = await Files.get_file_by_id(fid)
    meta = (current.meta or {}) if current is not None else {}
    if meta.get(DIGEST) == digest:
        return False
    if meta.get('soev_job') is not None:
        raise ingest.IngestBusy(fid)
    client = client if client is not None else identity.build_client()
    key = await ensure_collection(user_id, client)
    if current is None:
        current = await Files.insert_new_file(
            user_id,
            FileForm(
                id=fid,
                filename=filename,
                path='',
                data={'status': 'pending'},
                meta={
                    'name': filename,
                    'content_type': 'text/markdown',
                    'size': len(text.encode()),
                    'status': 'pending',
                    'meeting_id': meeting_id,
                },
            ),
        )
        if current is None:
            raise RuntimeError('The meeting document could not be recorded')
    elif current.filename != filename:
        current = await Files.update_file_name_by_id(fid, filename) or current
    await ingest.submit(current, collection_key=key, user_id=user_id, text=text, client=client)
    await Files.update_file_metadata_by_id(fid, {DIGEST: digest, 'size': len(text.encode())})
    return True


def schedule_sync(user_id: str, meeting_id: str, read: dict) -> None:
    """Keep the meeting's document in step in the background; a read never waits for it or fails on it.

    A version that changes while an earlier one is still being ingested is submitted once that one is
    done, without waiting for another read: the page stops reading a meeting once nothing happens in it.
    """
    if not enabled() or not settled(read):
        return
    _latest[meeting_id] = (user_id, read['state'])
    if meeting_id in _in_flight:
        return
    _in_flight.add(meeting_id)
    asyncio.get_running_loop().create_task(_keep_in_step(meeting_id))


async def _keep_in_step(meeting_id: str) -> None:
    """Submit the newest state of the meeting until nothing newer arrived and nothing was busy."""
    try:
        for _ in range(BUSY_RETRIES):
            user_id, state = _latest[meeting_id]
            try:
                await sync(user_id, meeting_id, state)
            except ingest.IngestBusy:
                await _pause(BUSY_WAIT_S)
                continue
            if _latest[meeting_id][1] is state:
                return
        log.warning('Meeting document still busy; the next read submits it')
    except Exception:
        log.warning('Meeting document not synced to knowledge', exc_info=True)
    finally:
        _in_flight.discard(meeting_id)
        _latest.pop(meeting_id, None)


async def forget(user_id: str, meeting_id: str, client: SoevClient | None = None) -> None:
    """Remove a deleted meeting's document from the knowledge base, and its file."""
    fid = file_id(user_id, meeting_id)
    current = await Files.get_file_by_id(fid)
    if current is None:
        return
    client = client if client is not None else identity.build_client()
    ref = f'owui:user:{user_id}'
    key = collection_key(user_id)
    try:
        if (current.meta or {}).get('soev_job') is not None:
            await ingest.cancel(current, client=client)
        else:
            await client.send(
                'DELETE',
                f'/v1/collections/{quote(key, safe="")}/documents/{quote(fid, safe="")}',
                None,
                as_user=ref,
                idempotency_key=f'meeting-doc-delete:{fid}:{(current.meta or {}).get(DIGEST, "")}',
            )
    except SoevApiError as error:
        if error.code not in {'not_found', 'collection_not_found', 'document_not_found'}:
            raise
    await Files.delete_file_by_id(fid)
