"""[Gradient] Relay one object of a soev-api chat thread to the browser, as the signed-in user.

soev-api (`GET /v1/chat/threads/{thread_id}/objects/{object_id}`) serves only the thread's owner, and only objects
that owner may read; every other caller gets the same 404 as an unknown object. Open WebUI keeps no copy and no
lookup of its own: the platform's answer is the authority. The sandbox's delivered files and their rendered pages
are such objects (`soev/sandbox_files.py`).
"""

import unicodedata
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from urllib.parse import quote, urlencode

from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from open_webui.soev import identity
from open_webui.soev.client import SoevApiError
from open_webui.soev.policy_jobs import v2_enabled
from open_webui.soev.threads import ThreadError

THREAD_ID = r'^[A-Za-z0-9_.-]{1,128}$'
OBJECT_ID = r'^[0-9a-f]{32}$'
#: Upstream headers the browser gets as they are.
_RELAYED = ('content-type', 'content-length', 'content-disposition', 'x-soev-content-sha256')
#: An object is untrusted content: never sniffed, never run as a page, never cached.
_FIXED = {
    'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "sandbox; default-src 'none'",
    'Cache-Control': 'private, no-store',
}


def valid_name(name: str) -> bool:
    """soev-api's rule for a download name: no control characters and no path separators."""
    return not any(unicodedata.category(char) == 'Cc' or char in '/\\' for char in name)


def _refusal(error: SoevApiError) -> ThreadError:
    if error.status == 401:
        return ThreadError(401, 'sign_in')
    if error.status in (403, 404):
        # Another person's thread or object reads as missing, as it does upstream.
        return ThreadError(404, 'unavailable')
    if error.status == 422:
        return ThreadError(422, 'invalid_request')
    return ThreadError(503, 'reconnect')


async def download(user, thread_id: str, object_id: str, name: str | None) -> StreamingResponse:
    if not v2_enabled():
        raise ThreadError(404, 'unavailable')
    if name is not None and not valid_name(name):
        raise ThreadError(422, 'invalid_request')
    path = f'/v1/chat/threads/{quote(thread_id, safe="")}/objects/{object_id}'
    if name is not None:
        path += '?' + urlencode({'name': name}, quote_via=quote)
    stack = AsyncExitStack()
    try:
        response = await stack.enter_async_context(
            identity.build_client().stream_response(path, as_user=identity.external_ref(user))
        )
    except SoevApiError as error:
        await stack.aclose()
        raise _refusal(error) from None
    except BaseException:
        await stack.aclose()
        raise
    headers = {key: response.headers[key] for key in _RELAYED if key in response.headers}
    headers.update(_FIXED)

    async def chunks() -> AsyncIterator[bytes]:
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await stack.aclose()

    return StreamingResponse(chunks(), status_code=200, headers=headers, background=BackgroundTask(stack.aclose))
