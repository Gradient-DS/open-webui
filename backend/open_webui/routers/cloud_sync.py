"""Verified-user routes for soev-api connections, schedule state and popup completion."""

from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from open_webui import env
from open_webui.config import CORS_ALLOW_ORIGIN
from open_webui.soev import capabilities, connect_page, identity, silent_connect
from open_webui.soev.availability import SoevRoute, require_soev
from open_webui.soev.client import SoevApiError
from open_webui.soev.cloud_sync import CloudSync
from open_webui.soev.request_cache import request_cache
from open_webui.utils.auth import get_verified_user
from open_webui.utils.tool_sources import selected_tool_sources
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator

router = APIRouter(route_class=SoevRoute)


def personal_servers_offered() -> bool:
    """[Gradient] Personal MCP servers serve only the agent route; soev-api advertises no capability for them."""
    return env.AGENT_API_ENABLED


async def cloud_sync(request: Request, user=Depends(get_verified_user)):
    from open_webui.soev.availability import ensure_configured

    ensure_configured()
    if 'knowledge_id' in request.path_params or request.url.path.endswith('/usage'):
        await capabilities.require(capabilities.CLOUD_SYNC)
    elif '/mailboxes' in request.url.path:
        await capabilities.require(capabilities.LIVE_MAIL)
    elif 'family' in request.path_params:
        family = request.path_params['family']
        await capabilities.require(capabilities.LIVE_MAIL if family == 'mail' else capabilities.LIVE_DOCUMENTS)
    elif (
        not await capabilities.refresh()
        & {
            capabilities.CLOUD_SYNC,
            capabilities.LIVE_DOCUMENTS,
            capabilities.LIVE_MAIL,
        }
        and not personal_servers_offered()
    ):
        await capabilities.require(capabilities.CLOUD_SYNC)
    try:
        client = identity.build_client()
        with request_cache():
            yield CloudSync(client, identity.external_ref(user))
    except SoevApiError as error:
        detail = {'code': error.code, 'detail': error.detail}
        if error.constraint is not None:
            detail['constraint'] = error.constraint
        raise HTTPException(status_code=error.status, detail=detail) from None


class SyncPolicy(BaseModel):
    providers_enabled: list[str]
    scope_shapes_allowed: dict[str, list[str]]
    min_cadence_minutes: int | None
    default_cadence_minutes: int | None


@router.get('/policy', response_model=SyncPolicy)
async def get_policy(user: object = Depends(get_verified_user)) -> SyncPolicy:
    if not await capabilities.has(capabilities.CLOUD_SYNC):
        return SyncPolicy(
            providers_enabled=[],
            scope_shapes_allowed={},
            min_cadence_minutes=None,
            default_cadence_minutes=None,
        )
    try:
        policy = await identity.build_client().get('/v1/sync-policy', as_user=identity.external_ref(user))
    except SoevApiError as error:
        detail = {'code': error.code, 'detail': error.detail}
        if error.constraint is not None:
            detail['constraint'] = error.constraint
        raise HTTPException(status_code=error.status, detail=detail) from None
    # [Gradient] A provider stays in the policy while its service is off: nobody can sync from it then.
    off = policy.get('providers_off', [])
    enabled = [provider for provider in policy['providers_enabled'] if provider not in off]
    return SyncPolicy.model_validate({**policy, 'providers_enabled': enabled})


class ConnectionForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['onedrive', 'outlook_mail', 'google_drive', 'confluence', 'mcp']
    # [Gradient] The personal MCP server to sign in to: required for `mcp`, refused for every other provider.
    server_id: UUID | None = None

    @model_validator(mode='after')
    def _server_only_for_mcp(self) -> 'ConnectionForm':
        if (self.provider == 'mcp') != (self.server_id is not None):
            raise ValueError('server_id is required for mcp and refused for other providers')
        return self


class McpServer(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    name: str
    sign_in: Literal['connected', 'required']
    connection_id: str | None


class McpServers(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    servers: list[McpServer]


class MailboxForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    address: str


class AuthorizationForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    silent: bool = False


class ScheduleForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    connection_id: str = Field(min_length=1, max_length=256)
    kind: Literal['content', 'acl_refresh']
    scope: dict[str, JsonValue]
    label: str | None = Field(default=None, max_length=512)
    path: str | None = Field(default=None, max_length=512)
    cadence_minutes: int | None = Field(default=None, gt=0)


@router.post('/connections')
async def create_connection(body: ConnectionForm, sync=Depends(cloud_sync), user=Depends(get_verified_user)):
    if body.server_id is not None:
        return await sync.create_connection(body.provider, server_id=str(body.server_id))
    return await sync.create_connection(body.provider, owner_email=user.email)


# [Gradient] The personal MCP servers the caller signs in to, their sign-in to each and their own connection.
@router.get('/mcp-servers', response_model=McpServers)
async def list_mcp_servers(request: Request, user=Depends(get_verified_user)) -> McpServers:
    if not personal_servers_offered():
        return McpServers(servers=[])
    async with asynccontextmanager(cloud_sync)(request, user) as sync:
        payload = await sync.mcp_servers()
    try:
        servers = McpServers.model_validate(payload)
        # The picker's server ids: the same id selects a server there and signs in to it here.
        if any(not selected_tool_sources([server.id]) for server in servers.servers):
            raise ValueError
    except (ValidationError, ValueError):
        raise HTTPException(502, detail='Invalid MCP servers response') from None
    return servers


@router.get('/connections')
async def list_connections(sync=Depends(cloud_sync)):
    return await sync.connections()


@router.get('/connections/{connection_id}')
async def get_connection(connection_id: str, sync=Depends(cloud_sync)):
    return await sync.connection(connection_id)


@router.get('/connections/{connection_id}/usage')
async def connection_usage(connection_id: str, sync=Depends(cloud_sync)):
    return await sync.connection_usage(connection_id)


@router.delete('/connections/{connection_id}', status_code=204)
async def revoke_connection(connection_id: str, sync=Depends(cloud_sync), user=Depends(get_verified_user)):
    connection = await sync.connection(connection_id)
    await sync.revoke_connection(connection_id)
    await silent_connect.decline(user.id, connection['source_kind'])
    return Response(status_code=204)


# The app's first load after a Microsoft login: live search starts on for what auto-connect connected.
@router.post('/live/auto')
async def grant_live(sync=Depends(cloud_sync), user=Depends(get_verified_user)):
    return {'families': await silent_connect.grant_live(user, sync)}


@router.post('/connections/{connection_id}/authorize')
async def authorize_connection(
    connection_id: str,
    body: AuthorizationForm | None = None,
    sync=Depends(cloud_sync),
    user=Depends(get_verified_user),
):
    connection = await sync.connection(connection_id)
    silent = body is not None and body.silent
    owner_email = user.email if silent or connection['source_kind'] == 'google_drive' else None
    return await sync.authorize(connection_id, owner_email=owner_email, silent=silent)


@router.get('/connect/done', response_class=HTMLResponse)
async def connect_done(
    request: Request,
    connection: str,
    result: Literal['pending', 'error', 'invalid', 'interaction_required'],
    user=Depends(get_verified_user),
):
    # A silent reconnect arrives here as a top-level page, not a popup: continue its chain.
    if await silent_connect.returned(user, connection):
        return RedirectResponse(
            await silent_connect.continue_chain(request, user, connection, result),
            status_code=302,
            headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'},
        )
    # Not capability-gated: the page only relays the popup's result to its opener.
    # The opener may live on another configured origin than this page (a dev
    # stack serves the frontend and the API on different ports); a message to
    # an origin the opener is not on is dropped by the browser, never seen.
    origins = [origin for origin in CORS_ALLOW_ORIGIN if origin != '*']
    return HTMLResponse(
        connect_page.render(connection, result, origins, request.headers.get('accept-language', 'en')),
        headers={'Cache-Control': 'no-store'},
    )


@router.post('/knowledge/{knowledge_id}/schedules', dependencies=[Depends(require_soev)])
async def create_schedule(knowledge_id: str, body: ScheduleForm, sync=Depends(cloud_sync)):
    return await sync.create_schedule(knowledge_id, body.model_dump(exclude_none=True))


@router.delete(
    '/knowledge/{knowledge_id}/schedules/{schedule_id}', status_code=204, dependencies=[Depends(require_soev)]
)
async def delete_schedule(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    await sync.schedule_action(knowledge_id, schedule_id, 'delete')
    return Response(status_code=204)


@router.get('/knowledge/{knowledge_id}/sync', dependencies=[Depends(require_soev)])
async def sync_status(knowledge_id: str, request: Request, user=Depends(get_verified_user)):
    # A platform without cloud sync has no schedules on any knowledge base; an
    # unknown capability set still refuses, so an outage is not shown as empty.
    if not await capabilities.has(capabilities.CLOUD_SYNC) and capabilities.known():
        return {'schedules': []}
    async with asynccontextmanager(cloud_sync)(request, user) as sync:
        return await sync.sync_status(knowledge_id)


@router.post('/knowledge/{knowledge_id}/sync', dependencies=[Depends(require_soev)])
async def sync_all(knowledge_id: str, sync=Depends(cloud_sync)):
    return await sync.sync_all(knowledge_id)


@router.post(
    '/knowledge/{knowledge_id}/schedules/{schedule_id}/run', status_code=201, dependencies=[Depends(require_soev)]
)
async def run_schedule(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    return await sync.schedule_action(knowledge_id, schedule_id, 'run')


# The same run, listing the whole folder so every file without a landed version is fetched again.
@router.post(
    '/knowledge/{knowledge_id}/schedules/{schedule_id}/retry_failed',
    status_code=201,
    dependencies=[Depends(require_soev)],
)
async def retry_failed_schedule(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    return await sync.schedule_action(knowledge_id, schedule_id, 'retry-failed')


@router.post(
    '/knowledge/{knowledge_id}/schedules/{schedule_id}/cancel', status_code=204, dependencies=[Depends(require_soev)]
)
async def cancel_schedule(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    await sync.schedule_action(knowledge_id, schedule_id, 'cancel')
    return Response(status_code=204)


@router.post(
    '/knowledge/{knowledge_id}/schedules/{schedule_id}/suspend', status_code=204, dependencies=[Depends(require_soev)]
)
async def suspend_schedule(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    await sync.schedule_action(knowledge_id, schedule_id, 'suspend')
    return Response(status_code=204)


@router.post(
    '/knowledge/{knowledge_id}/schedules/{schedule_id}/resume', status_code=204, dependencies=[Depends(require_soev)]
)
async def resume_schedule(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    await sync.schedule_action(knowledge_id, schedule_id, 'resume')
    return Response(status_code=204)


@router.get('/knowledge/{knowledge_id}/schedules/{schedule_id}/skipped', dependencies=[Depends(require_soev)])
async def skipped_items(knowledge_id: str, schedule_id: str, sync=Depends(cloud_sync)):
    return await sync.skipped_items(knowledge_id, schedule_id)


@router.get('/connections/{connection_id}/live/{family}')
async def live_grants(connection_id: str, family: Literal['live_documents', 'mail'], sync=Depends(cloud_sync)):
    return await sync.live_grants(connection_id, family)


@router.post('/connections/{connection_id}/live/{family}')
async def enable_live_family(connection_id: str, family: Literal['live_documents', 'mail'], sync=Depends(cloud_sync)):
    return await sync.enable_live_family(connection_id, family)


@router.get('/connections/{connection_id}/mailboxes')
async def list_mailboxes(connection_id: str, sync=Depends(cloud_sync)):
    return await sync.mailboxes(connection_id)


@router.post('/connections/{connection_id}/mailboxes')
async def add_mailbox(connection_id: str, body: MailboxForm, sync=Depends(cloud_sync)):
    return await sync.add_mailbox(connection_id, body.address)


@router.delete('/connections/{connection_id}/mailboxes/{address:path}', status_code=204)
async def remove_mailbox(connection_id: str, address: str, sync=Depends(cloud_sync)):
    await sync.remove_mailbox(connection_id, address)
    return Response(status_code=204)
