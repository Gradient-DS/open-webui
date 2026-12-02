"""Subject-scoped connection and schedule calls through the existing soev-api client."""

import re
from urllib.parse import quote
from uuid import uuid4

from open_webui.soev.client import SoevApiError, SoevClient

# A skip code or reason as soev-sync stores it (snake_case), never free text.
_FIXED_CODE = re.compile(r'[a-z][a-z0-9_]{0,63}')


class CloudSync:
    def __init__(self, client: SoevClient, user_ref: str):
        self.client = client
        self.user_ref = user_ref

    async def _get(self, path: str) -> dict:
        return await self.client.get(path, as_user=self.user_ref)

    async def _send(self, method: str, path: str, body: dict | None = None) -> dict | None:
        return await self.client.send(method, path, body, as_user=self.user_ref, idempotency_key=str(uuid4()))

    async def connections(self) -> list[dict]:
        return [row async for row in self.client.pages('/v1/connections', as_user=self.user_ref)]

    async def connection(self, connection_id: str) -> dict:
        return await self._get(f'/v1/connections/{quote(connection_id, safe="")}')

    async def live_grants(self, connection_id: str, family: str) -> list[dict]:
        await self.connection(connection_id)
        result = await self._get(f'/v1/connections/{quote(connection_id, safe="")}/live-grants')
        return [grant for grant in result['data'] if family in grant['families']]

    async def enable_live_family(self, connection_id: str, family: str) -> dict:
        grants = await self.live_grants(connection_id, family)
        path = f'/v1/connections/{quote(connection_id, safe="")}/live-grants'
        for grant in grants:
            if grant['lifecycle'] == 'enabled':
                return grant
            if grant['lifecycle'] == 'suspended':
                return await self._send('PATCH', f'{path}/{quote(grant["id"], safe="")}', {'enabled': True})
        return await self.client.send(
            'POST',
            path,
            {'families': [family]},
            as_user=self.user_ref,
            idempotency_key=f'live:{family}:{connection_id}',
        )

    async def mailboxes(self, connection_id: str) -> dict:
        return await self._get(f'/v1/connections/{quote(connection_id, safe="")}/mailboxes')

    async def add_mailbox(self, connection_id: str, address: str) -> dict:
        return await self._send(
            'POST', f'/v1/connections/{quote(connection_id, safe="")}/mailboxes', {'address': address}
        )

    async def remove_mailbox(self, connection_id: str, address: str) -> None:
        await self._send(
            'DELETE', f'/v1/connections/{quote(connection_id, safe="")}/mailboxes/{quote(address, safe="")}'
        )

    async def connection_usage(self, connection_id: str) -> dict:
        await self.connection(connection_id)
        knowledge_ids: set[str] = set()
        async for schedule in self.client.pages(
            '/v1/schedules', as_user=self.user_ref, params={'connection_id': connection_id}
        ):
            knowledge_ids.update(schedule['subscribers'])
        return {'knowledge_ids': sorted(knowledge_ids)}

    async def authorize(self, connection_id: str, owner_email: str | None = None, *, silent: bool = False) -> dict:
        body = {'owner_email': owner_email} if owner_email is not None else None
        if silent:
            body = {**(body or {}), 'silent': True}
        return await self._send('POST', f'/v1/connections/{quote(connection_id, safe="")}/authorize', body)

    async def open_connection(self, provider: str, server_id: str | None = None) -> dict:
        """The user's connection for this provider: soev-api creates one only when none is held.

        A personal MCP server (`mcp`) names its server: the user holds one connection per server.
        """
        body = {'source_kind': provider, 'credential_kind': 'user_oauth'}
        if server_id is not None:
            body['server_id'] = server_id
        return await self._send('POST', '/v1/connections', body)

    async def mcp_servers(self) -> dict:
        """[Gradient] The MCP servers the user signs in to with their own account, and their sign-in to each."""
        return await self._get('/v1/mcp-servers')

    async def create_connection(
        self, provider: str, owner_email: str | None = None, *, server_id: str | None = None
    ) -> dict:
        """Start consent for a new connection, or reuse the one the user already holds.

        soev-api keeps one connection per owner and provider (per server for `mcp`) and answers a
        create with the existing row. A healthy enabled one needs no consent (no authorize URL):
        the caller enables its live family on it. Any other row gets consent as usual.
        """
        connection = await self.open_connection(provider, server_id)
        if connection.get('lifecycle') == 'enabled' and not connection.get('last_error'):
            return {'connection_id': connection['id'], 'authorize_url': None}
        authorization = await self.authorize(connection['id'], owner_email if provider == 'google_drive' else None)
        return {'connection_id': connection['id'], 'authorize_url': authorization['authorize_url']}

    async def revoke_connection(self, connection_id: str) -> None:
        await self._send('DELETE', f'/v1/connections/{quote(connection_id, safe="")}')

    async def create_schedule(self, collection_key: str, body: dict) -> dict:
        return await self._send('POST', '/v1/schedules', {**body, 'collection_key': collection_key})

    async def schedule_action(self, collection_key: str, schedule_id: str, action: str) -> dict | None:
        path = f'/v1/schedules/{quote(schedule_id, safe="")}'
        schedule = await self._get(path)
        if collection_key not in schedule['subscribers']:
            raise SoevApiError(404, 'connection_not_found', 'No such schedule in this collection')
        if action == 'delete':
            return await self._send('DELETE', f'{path}?collection_key={quote(collection_key, safe="")}')
        return await self._send('POST', f'{path}/{action}')

    async def sync_all(self, collection_key: str) -> dict:
        """Run every content schedule the user owns in this KB; refusals come back per schedule."""
        return await self._send('POST', f'/v1/collections/{quote(collection_key, safe="")}/sync')

    async def skipped_items(self, collection_key: str, schedule_id: str) -> list[dict]:
        await self._get(f'/v1/collections/{quote(collection_key, safe="")}')
        schedule = await self._get(f'/v1/schedules/{quote(schedule_id, safe="")}')
        if collection_key not in schedule['subscribers']:
            raise SoevApiError(404, 'connection_not_found', 'No such schedule in this collection')
        run = schedule.get('last_run')
        if schedule['kind'] != 'content' or not run:
            return []
        job = await self._get(f'/v1/jobs/{quote(run["id"], safe="")}?include_items=true')
        names = {
            row['source_id']: row.get('title') or row.get('filename')
            async for row in self.client.pages(
                f'/v1/collections/{quote(collection_key, safe="")}/documents', as_user=self.user_ref
            )
        }
        skipped = {}
        for item in job.get('items', []):
            if item['status'] == 'succeeded' or item['source_id'] in skipped:
                continue
            # soev-sync files most skips under the generic internal_error code
            # and keeps the specific reason (item_too_large, timed_out, ...) in
            # the detail, which is the one worth showing.
            code = item.get('code')
            code = (item.get('detail') if code in (None, 'internal_error') else code) or code or item['status']
            # Only fixed codes reach the browser, which maps them to a sentence;
            # anything else (free text from a detail) reads as the generic error.
            reason = item.get('reason')
            skipped[item['source_id']] = {
                'source_id': item['source_id'],
                'name': item.get('title') or names.get(item['source_id']) or item['source_id'],
                'code': code if _FIXED_CODE.fullmatch(code) else 'internal_error',
                'reason': reason if isinstance(reason, str) and _FIXED_CODE.fullmatch(reason) else None,
            }
        return list(skipped.values())

    async def sync_status(self, collection_key: str, *, catalog: tuple[dict | None, dict] | None = None) -> dict:
        collection, page = (
            catalog
            if catalog is not None
            else await self.client.read_pages(
                [
                    {'resource': 'collection', 'collection_key': collection_key},
                    {'resource': 'schedules', 'query': {'collection_key': collection_key, 'limit': 200}},
                ],
                as_user=self.user_ref,
            )
        )
        if collection is None:
            raise SoevApiError(404, 'collection_not_found', 'Resource not found')
        schedules = (page or {}).get('data', [])
        connection_ids = sorted({schedule['connection_id'] for schedule in schedules})
        connections = {}
        for offset in range(0, len(connection_ids), 14):
            selected = connection_ids[offset : offset + 14]
            views = await self.client.read_many(
                [{'resource': 'connection', 'connection_id': key} for key in selected], as_user=self.user_ref
            )
            for key, view in zip(selected, views, strict=True):
                if view is None:
                    raise SoevApiError(404, 'connection_not_found', 'Resource not found')
                connections[key] = view
        return {
            'schedules': [{**schedule, 'connection': connections[schedule['connection_id']]} for schedule in schedules]
        }
