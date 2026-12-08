"""[Gradient] An assistant's skill folder, mounted in the models namespace: thin relays to the platform collection.

The owner writes; everyone who may use the assistant reads (lists and exports). The platform checks the same again
on the collection, as the requester (`soev/assistant_skills.py`).
"""

import asyncio
import hashlib
import tempfile
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from open_webui.constants import ERROR_MESSAGES
from open_webui.internal.db import get_async_session
from open_webui.models.access_grants import AccessGrants
from open_webui.models.models import ModelModel, Models
from open_webui.soev import assistant_skills, knowledge_sharing
from open_webui.soev.availability import SoevRoute, require_soev
from open_webui.utils.assistant_skill_bundles import MAX_COMPRESSED, skill_name, validate_path
from open_webui.utils.auth import get_verified_user
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(route_class=SoevRoute)

_MESSAGES = {
    'path': (
        'Gebruik een relatief pad van maximaal 255 tekens, zonder lege delen, puntdelen of backslashes. '
        'SKILL.md en soev.json zijn gereserveerd in de hoofdmap.',
        'Use a relative path of at most 255 characters, without empty segments, dot segments or backslashes. '
        'SKILL.md and soev.json are reserved at the root.',
    ),
    'count': (
        'De skillmap mag maximaal 498 bestanden bevatten (500 items inclusief SKILL.md en soev.json).',
        'The skill folder allows at most 498 files (500 entries including SKILL.md and soev.json).',
    ),
    'size': ('De skillmap mag niet groter zijn dan 25 MiB.', 'The skill folder must not exceed 25 MiB.'),
    'empty': ('Een skillbestand mag niet leeg zijn.', 'A skill file cannot be empty.'),
    'description': (
        'De skillbeschrijving moet 1 tot 1024 tekens bevatten.',
        'The skill description must contain 1 to 1024 characters.',
    ),
    'refused': ('Het skillbestand kon niet worden opgeslagen.', 'The skill file could not be stored.'),
}


def _refusal(request: Request, reason: str, status_code: int = 400) -> HTTPException:
    nl, en = _MESSAGES[reason]
    return HTTPException(status_code, nl if request.headers.get('accept-language', '').lower().startswith('nl') else en)


def _refused(request: Request, error: ValueError) -> HTTPException:
    """A folder rule's refusal (`utils/assistant_skill_bundles.py` raises its reason); anything else is a fault."""
    if str(error) not in _MESSAGES:
        raise error
    return _refusal(request, str(error))


async def _assistant(id: str, user, db: AsyncSession, *, write: bool) -> ModelModel:
    """The assistant, if the caller may read it, or write its folder (its owner only)."""
    model = await Models.get_model_by_id(id, db=db)
    if model is None or not model.base_model_id:
        raise HTTPException(404, ERROR_MESSAGES.NOT_FOUND)
    if model.user_id == user.id:
        return model
    if write or not await AccessGrants.has_access(
        user_id=user.id, resource_type='model', resource_id=id, permission='read', db=db
    ):
        raise HTTPException(403, ERROR_MESSAGES.ACCESS_PROHIBITED)
    return model


class AssistantSkillFileResponse(BaseModel):
    path: str
    size: int


class AssistantSkillFileStored(AssistantSkillFileResponse):
    # 'processing': accepted, still being published; it is listed once stored.
    status: str


@router.get(
    '/id/{id:path}/skill-files', response_model=list[AssistantSkillFileResponse], dependencies=[Depends(require_soev)]
)
async def list_assistant_skill_files(
    id: str, user=Depends(get_verified_user), db: AsyncSession = Depends(get_async_session)
):
    model = await _assistant(id, user, db, write=False)
    return [AssistantSkillFileResponse(**file) for file in await assistant_skills.files(model.id)]


@router.put('/id/{id:path}/skill-files', response_model=AssistantSkillFileStored, dependencies=[Depends(require_soev)])
async def put_assistant_skill_file(
    id: str,
    request: Request,
    path: Annotated[str, Form(max_length=255)],
    file: Annotated[UploadFile, File()],
    user=Depends(get_verified_user),
    db: AsyncSession = Depends(get_async_session),
):
    model = await _assistant(id, user, db, write=True)
    try:
        validate_path(path)
    except ValueError as error:
        raise _refused(request, error) from None
    # The request's own bytes, spooled for one transfer; nothing is stored here.
    spool = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
    try:
        digest, size = hashlib.sha256(), 0
        while chunk := await file.read(64 * 1024):
            size += len(chunk)
            if size > MAX_COMPRESSED:
                raise _refusal(request, 'size', 413)
            digest.update(chunk)
            await asyncio.to_thread(spool.write, chunk)
        if size == 0:
            raise _refusal(request, 'empty')
        async with knowledge_sharing._locks.setdefault(model.user_id, asyncio.Lock()):
            status = await assistant_skills.put_file(
                model, path, spool, size=size, sha256=digest.hexdigest(), content_type=file.content_type
            )
    except ValueError as error:
        raise _refused(request, error) from None
    except assistant_skills.SkillFileRefused:
        raise _refusal(request, 'refused', 422) from None
    finally:
        spool.close()
    return AssistantSkillFileStored(path=path, size=size, status=status)


@router.delete('/id/{id:path}/skill-files', response_model=bool, dependencies=[Depends(require_soev)])
async def delete_assistant_skill_file(
    id: str,
    request: Request,
    path: str = Query(max_length=255),
    user=Depends(get_verified_user),
    db: AsyncSession = Depends(get_async_session),
):
    model = await _assistant(id, user, db, write=True)
    try:
        validate_path(path)
    except ValueError as error:
        raise _refused(request, error) from None
    async with knowledge_sharing._locks.setdefault(model.user_id, asyncio.Lock()):
        try:
            await assistant_skills.delete_file(model, path)
        except assistant_skills.SkillFileRefused:
            raise _refusal(request, 'refused', 422) from None
    return True


@router.get(
    '/id/{id:path}/skill',
    response_class=Response,
    responses={200: {'content': {'application/zip': {'schema': {'type': 'string', 'format': 'binary'}}}}},
    dependencies=[Depends(require_soev)],
)
async def export_assistant_skill(
    id: str, request: Request, user=Depends(get_verified_user), db: AsyncSession = Depends(get_async_session)
):
    model = await _assistant(id, user, db, write=False)
    try:
        body = await assistant_skills.bundle(model)
    except ValueError as error:
        raise _refused(request, error) from None
    return Response(
        body,
        media_type='application/zip',
        headers={
            'Content-Disposition': f'attachment; filename="{skill_name(model.name)}.skill"',
            'X-Content-Type-Options': 'nosniff',
        },
    )
