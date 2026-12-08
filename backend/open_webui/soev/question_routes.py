"""[Claude] Answer the question the agent asks before a tool call that changes data (GRA-892).

`POST /api/v1/chats/{id}/messages/{message_id}/answer` with exactly `{"answering": "<question id>", "approve":
true|false}` sends `{"answering", "input": {"approve"}}` to the message's thread and streams the turn on into that
same message: through the chat's socket as a chat task (as `/api/chat/completions` does), or, for platform threads
(`ENABLE_V2_THREADS`), as the response's own stream. Only the chat's owner answers; soev-api checks the rest
(the person, the consent, the sign-in) and signs a yes into that one call's grant (GRA-889).

A stored card is shown again on a reload only while its thread still waits on it: `refresh_questions` reads the
thread's status when a chat with a card opens.
"""

import asyncio
import logging
from typing import Annotated
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse

from open_webui.constants import ERROR_MESSAGES
from open_webui.env import AGENT_API_ENABLED
from open_webui.models.chats import Chats
from open_webui.soev import acting, identity, threads, tool_questions
from open_webui.soev.client import SoevApiError
from open_webui.utils.auth import get_verified_user
from open_webui.utils.chat_id import get_temporary_chat_session_id, is_temporary_chat_id

log = logging.getLogger(__name__)
router = APIRouter()


class AnswerForm(BaseModel):
    """The user's yes or no to the question an assistant message shows. Nothing else is sent to soev-api."""

    model_config = ConfigDict(extra='forbid', strict=True)
    # The question's event id, `stream:seq`, as the thread's `status.pending` names it.
    answering: Annotated[str, Field(pattern=r'^[A-Za-z0-9_.-]{1,128}:[0-9]{1,9}$')]
    approve: bool


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)


async def _owned_message(request: Request, chat_id: str, message_id: str, user) -> dict:
    """The answered assistant message of the caller's own chat; anything else is the same 404."""
    if threads.enabled():
        # A platform thread's read is the authority (as in ChatPaths.record): soev-api refuses another's thread.
        return {}
    if is_temporary_chat_id(chat_id):
        from open_webui.socket.main import SESSION_POOL

        session = SESSION_POOL.get(get_temporary_chat_session_id(chat_id))
        if session is None or session.get('id') != user.id:
            raise _not_found()
        return {}
    chat = await Chats.get_chat_by_id(chat_id)
    if chat is None or chat.user_id != user.id:
        raise _not_found()
    message = await Chats.get_message_by_id_and_message_id(chat_id, message_id)
    if not message or message.get('role') != 'assistant':
        raise _not_found()
    return message


@router.post('/{id}/messages/{message_id}/answer')
async def answer_question(
    request: Request,
    id: str,
    message_id: str,
    form_data: AnswerForm,
    user=Depends(get_verified_user),
):
    from open_webui.soev.thread_routes import NO_STORE
    from open_webui.utils.agent_v2 import answer_agent_v2

    if not AGENT_API_ENABLED:
        raise _not_found()
    message = await _owned_message(request, id, message_id, user)
    metadata = {
        'user_id': user.id,
        'chat_id': id,
        'message_id': message_id,
        # The middleware continues the message's output instead of starting a new one.
        'assistant_message_id': message_id,
        'user_language': request.headers.get('accept-language', 'en'),
        'filter_ids': [],
        'features': {},
        'params': {},
    }
    organizations = request.app.state.thread_organizations if threads.enabled() else None
    response = await answer_agent_v2(
        metadata, answering=form_data.answering, approve=form_data.approve, organizations=organizations
    )
    if isinstance(response, JSONResponse) or threads.enabled() or is_temporary_chat_id(id):
        # A refusal, or a stream the browser reads itself: platform threads and temporary chats keep no messages.
        response.headers.update(NO_STORE)
        return response
    task_id = str(uuid4())
    metadata['task_id'] = task_id
    await _start(request, user, {**metadata, 'model': message.get('model')}, response, task_id)
    return {'status': True, 'task_ids': [task_id], 'chat_id': id, 'message_id': message_id}


async def _start(request: Request, user, metadata: dict, response, task_id: str) -> None:
    """Stream the answered turn into the stored message as a chat task: the stop button cancels it, which stops the
    turn (an answered call already on its way still answers, decision 74)."""
    from open_webui.socket.main import get_event_emitter
    from open_webui.tasks import cleanup_task, create_task, has_active_tasks
    from open_webui.utils.middleware import build_chat_response_context, process_chat_response

    chat_id = metadata['chat_id']
    model_id = metadata.pop('model', None) or ''
    model = request.app.state.MODELS.get(model_id) or {'id': model_id}
    form_data = {'model': model_id, 'messages': [], 'stream': True, 'metadata': metadata}
    emitter = await get_event_emitter(metadata, update_db=False)

    async def stream() -> None:
        try:
            ctx = await build_chat_response_context(request, form_data, user, model, metadata, None, [])
            await process_chat_response(response, ctx)
        except asyncio.CancelledError:
            if emitter:
                await asyncio.shield(emitter({'type': 'chat:tasks:cancel'}))
            raise
        except Exception:
            log.exception('The answered turn could not be streamed into its message')
            if emitter:
                await emitter({'type': 'chat:tasks:cancel'})
        finally:
            try:
                await cleanup_task(request.app.state.redis, task_id, chat_id)
                if emitter and not await has_active_tasks(request.app.state.redis, chat_id):
                    await asyncio.shield(emitter({'type': 'chat:active', 'data': {'active': False}}))
            except Exception:
                pass

    await create_task(request.app.state.redis, stream(), id=chat_id, task_id=task_id)
    if emitter:
        await emitter({'type': 'chat:active', 'data': {'active': True}})


async def refresh_questions(chat_id: str, chat: dict, user_id: str, *, owner_id: str) -> dict:
    """[Claude] Show a card stored on a message only while its thread still waits on that question: read the thread's
    status for each message that holds one, and keep the card the status gives (or none) with the message.

    Only the chat's owner answers: anyone else the chat is shared with reads it without its cards."""
    if not AGENT_API_ENABLED or threads.enabled() or not isinstance(chat, dict):
        return chat
    messages = (chat.get('history') or {}).get('messages')
    if not isinstance(messages, dict):
        return chat
    asking = {
        message_id: message
        for message_id, message in messages.items()
        if isinstance(message, dict) and isinstance(message.get('question'), dict)
    }
    if not asking:
        return chat
    if user_id != owner_id:
        for message in asking.values():
            message['question'] = None
        return chat
    client = identity.build_client()
    requester = acting.requester_ref() or f'owui:user:{user_id}'
    for message_id, message in asking.items():
        bookmark = (message.get('meta') or {}).get('agent_v2')
        if not isinstance(bookmark, dict) or not isinstance(bookmark.get('thread_id'), str):
            current = None
        else:
            try:
                thread = await client.get(
                    f'/v1/chat/threads/{quote(bookmark["thread_id"], safe="")}', as_user=requester, cache=False
                )
            except SoevApiError as error:
                if error.status != 404:
                    # Not known now: the card stays, and an answer finds out.
                    log.warning('Could not read whether a question still waits (%s)', error.status)
                    continue
                thread = {}
            events = [event for event in thread.get('events') or [] if event.get('stream') == 'root']
            opening = tool_questions.opening_input(events)
            offered = tool_questions.offered_tools(((opening or {}).get('payload') or {}).get('payload'))
            current = tool_questions.waiting_card(thread.get('status'), offered, tool_questions.output_calls(events))
        if current != message['question']:
            message['question'] = current
            await Chats.upsert_message_to_chat_by_id_and_message_id(
                chat_id, message_id, {'question': current}, touch=False
            )
    return chat
