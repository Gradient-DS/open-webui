"""Model the chat relay contract while FakeSoevApi admits each request."""

import asyncio
import copy
import hashlib
import json
import unicodedata
from collections.abc import AsyncIterator
from typing import Any

import httpx


def frame(kind: str, position: int, payload: dict[str, Any], *, stream: str = 'root') -> dict[str, Any]:
    return {
        'type': kind,
        'position': position,
        'id': f'{stream}:{position - 1}',
        'stream': stream,
        'seq': position - 1,
        'actor': 'user' if kind == 'input' else 'model',
        'origin': None,
        'ts': '2026-09-19T12:00:00Z',
        'payload': payload,
    }


def _answer(value: Any) -> bool:
    """Whether an input is an answer to an approval question: exactly a yes or a no."""
    return isinstance(value, dict) and set(value) == {'approve'} and type(value['approve']) is bool


def sse(kind: str, data: dict[str, Any]) -> bytes:
    position = f'id: {data["position"]}\n' if kind != 'status' and 'position' in data else ''
    return f'{position}event: {kind}\ndata: {json.dumps(data)}\n\n'.encode()


class Tail(httpx.AsyncByteStream):
    def __init__(self, content: bytes, *, close: bool = False) -> None:
        self.content = content
        self.close = close
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.content
        if not self.close:
            await asyncio.Event().wait()

    async def aclose(self) -> None:
        self.closed = True


class FakeChatApi:
    def __init__(self) -> None:
        self.threads: dict[str, dict[str, Any]] = {}
        self.turns: list[list[tuple[str, dict[str, Any]]]] = []
        self.requests: list[httpx.Request] = []
        self.close_after: int | None = None
        self.tails: list[Tail] = []
        self.tail_closes = False
        self.terminal_state = 'finished'
        self.next_thread = 0
        # What soev-api adds to a turn's input before the agents host records it, such as `tool_sources`.
        self.injected: dict[str, Any] = {}

    def handle(self, request: httpx.Request, body: dict | None, owner: tuple[str, str | None]) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == '/v1/chat/threads:reserve':
            return self._reserve(request, body or {}, owner)
        parts = request.url.path.split('/')[4:]
        if not parts or parts == ['']:
            return self._open(request, body or {}, owner)
        thread = self.threads.get(parts[0])
        if thread is None or thread['owner'] != owner:
            return self.problem(404, 'not_found')
        operation = parts[1] if len(parts) > 1 else 'read'
        if request.method == 'DELETE' and operation == 'read':
            del self.threads[parts[0]]
            return httpx.Response(204)
        return self._operation(request, body or {}, thread, operation)

    @staticmethod
    def problem(status: int, code: str, detail: str | None = None) -> httpx.Response:
        return httpx.Response(
            status,
            json={'status': status, 'code': code, 'detail': detail or code},
            headers={'Content-Type': 'application/problem+json'},
        )

    @staticmethod
    def metadata(request: httpx.Request, current: dict) -> httpx.Response:
        def headers():
            digest = hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()
            return {'ETag': f'"{digest}"'}

        if request.method == 'PATCH':
            if request.headers.get('If-Match') != headers()['ETag']:
                return FakeChatApi.problem(412, 'precondition_failed')
            changes = json.loads(request.content)
            if 'title' in changes:
                title = changes['title']
                current['title'] = unicodedata.normalize('NFC', title).strip() or None if title is not None else None
            if 'preferences' in changes:
                preferences = changes['preferences']
                if 'tags' in preferences:
                    preferences['tags'] = list(
                        dict.fromkeys(
                            '_'.join(unicodedata.normalize('NFC', tag.casefold()).split())
                            for tag in preferences['tags']
                        )
                    )
                current['preferences'] = preferences
                current['tags'] = preferences.get('tags', [])
            saved = {key: current[key] for key in ('thread_id', 'title', 'preferences', 'tags')}
            return httpx.Response(200, json=saved, headers=headers())
        return httpx.Response(200, json=current, headers=headers())

    def _new(self, owner: tuple[str, str | None], events: list[dict]) -> dict[str, Any]:
        self.next_thread += 1
        thread_id = f'thr-{self.next_thread}'
        thread = {'thread_id': thread_id, 'owner': owner, 'events': events, 'state': 'finished'}
        self.threads[thread_id] = thread
        return thread

    def _open(self, request: httpx.Request, body: dict, owner: tuple[str, str | None]) -> httpx.Response:
        if request.method != 'POST' or 'agent' not in body:
            return self.problem(422, 'invalid_field')
        if refused := self._refusal(body, opening=True):
            return refused
        if 'thread_id' in body:
            thread = self.threads.get(body['thread_id'])
            if thread is None or thread['owner'] != owner:
                return self.problem(404, 'not_found')
            if thread['state'] != 'reserved' or thread['agent'] != body['agent']:
                return self.problem(409, 'thread_active')
            thread['events'].append(frame('opened', 1, {'agent': body['agent']}))
        else:
            thread = self._new(owner, [frame('opened', 1, {'agent': body['agent']})])
        return self._run(request, body, thread, opening=True)

    def _reserve(self, request: httpx.Request, body: dict, owner: tuple[str, str | None]) -> httpx.Response:
        if (
            request.method != 'POST'
            or set(body) - {'agent', 'title', 'temporary'}
            or not isinstance(body.get('agent'), str)
            or not body['agent']
            or body.get('title') is not None
            and not isinstance(body['title'], str)
            or type(body.get('temporary', False)) is not bool
        ):
            return self.problem(422, 'invalid_field')
        thread = self._new(owner, [])
        thread.update(
            state='reserved', agent=body['agent'], title=body.get('title'), temporary=body.get('temporary', False)
        )
        return httpx.Response(200, json={'thread_id': thread['thread_id']})

    def _operation(self, request: httpx.Request, body: dict, thread: dict, operation: str) -> httpx.Response:
        if operation == 'read':
            return httpx.Response(200, json=self._view(thread))
        if operation == 'events':
            after = int(request.headers.get('Last-Event-ID', '0'))
            tail = Tail(
                b''.join(sse(event['type'], event) for event in thread['events'] if event['position'] > after),
                close=self.tail_closes,
            )
            self.tails.append(tail)
            return httpx.Response(200, stream=tail, headers={'Content-Type': 'text/event-stream'})
        if operation == 'fork':
            at = body.get('at', 0)
            if not 1 <= at <= len(thread['events']):
                return self.problem(422, 'invalid_field')
            branch = self._new(thread['owner'], copy.deepcopy(thread['events'][:at]))
            # As in the runtime: a copied input without its answer leaves work nobody is on.
            if branch['events'][-1]['type'] == 'input':
                branch['state'] = 'interrupted'
            return httpx.Response(201, json=self._view(branch), headers=self._headers(branch))
        if operation == 'inputs':
            if thread['state'] in {'running', 'interrupted'}:
                return self.problem(409, 'thread_active', thread['state'])
            return self._run(request, body, thread)
        if operation == 'resume':
            thread['state'] = 'finished'
            return self._response(request, thread, [])
        if operation == 'cancel':
            return self._cancel(thread, body)
        return self.problem(404, 'not_found')

    def _refusal(self, body: dict, *, opening: bool) -> httpx.Response | None:
        """soev-api refuses unknown body fields; the soev chat agent's input is
        ``{text, knowledge?, tools?, context?, documents?}``, each knowledge entry naming a KB by its key."""
        allowed = {'input', 'model', 'principals'} | (
            {'agent', 'title', 'temporary', 'thread_id'} if opening else {'answering'}
        )
        if set(body) - allowed:
            return self.problem(400, 'unknown_field')
        if 'answering' in body:
            # An answer is exactly `{answering, input}` (GRA-889), and the agents host takes only a yes or a no.
            if set(body) != {'answering', 'input'}:
                return self.problem(400, 'unknown_field')
            if not _answer(body['input']):
                return self.problem(422, 'invalid_field')
            return None
        turn = body.get('input')
        if (
            not isinstance(turn, dict)
            or set(turn)
            - {
                'text',
                'knowledge',
                'tools',
                'context',
                'attachments',
                'attachment_collection',
                'documents',
                'chats',
                'images',
                'tool_source_ids',  # [Gradient] Consented per-input external connections.
            }
            or not isinstance(turn.get('text'), str)
            or turn.get('documents', 'off') not in ('off', 'auto', 'required')
            or not all(isinstance(entry, dict) and entry.get('key') for entry in turn.get('knowledge', []))
            or not isinstance(turn.get('chats', []), list)
            or not isinstance(turn.get('images', []), list)
            or len(turn.get('images', [])) > 4
            or len(turn.get('chats', [])) > 10
            or any(
                not isinstance(entry, dict) or set(entry) != {'thread_id'} or not isinstance(entry['thread_id'], str)
                for entry in turn.get('chats', [])
            )
        ):
            return self.problem(422, 'invalid_field')
        return None

    def _cancel(self, thread: dict, body: dict) -> httpx.Response:
        # An answer continues its turn: a cancel names the input that opened the turn, never the answer's.
        inputs = [
            event['position']
            for event in thread['events']
            if event['type'] == 'input' and not _answer(event['payload'].get('payload'))
        ]
        if 'input' not in body and thread['state'] in {'running', 'waiting'}:
            inputs = [None]
        if not inputs or body.get('input') != inputs[-1] or thread['state'] not in {'running', 'waiting'}:
            return self.problem(409, 'thread_active')
        thread['events'].append(frame('cancelled', len(thread['events']) + 1, {}))
        thread['state'] = 'cancelled'
        thread['pending'] = []
        return httpx.Response(200, json=self._view(thread))

    def _run(self, request: httpx.Request, body: dict, thread: dict, *, opening: bool = False) -> httpx.Response:
        if refused := self._refusal(body, opening=opening):
            return refused
        # While a question waits, only its answer is accepted (decision 68); an answer names a waiting question.
        if thread['state'] == 'waiting' and 'answering' not in body:
            return self.problem(409, 'thread_active', 'a request waits for an answer that names it')
        if 'answering' in body and body['answering'] not in [request['id'] for request in thread.get('pending', [])]:
            return self.problem(422, 'invalid_field', f'the request {body["answering"]!r} is not waiting')
        recorded = [('opened', thread['events'][0])] if opening else []
        turn_input = body['input'] if 'answering' in body else {**body['input'], **self.injected}
        event = frame('input', len(thread['events']) + 1, {'payload': turn_input})
        thread['events'].append(event)
        recorded.append(('input', event))
        answer = f'Answer: {body["input"]["text"]}' if 'text' in body['input'] else 'Answered.'
        turn = self.turns.pop(0) if self.turns else [('model_output', {'content': answer})]
        state = self.terminal_state
        for scripted, payload in turn:
            # [Claude] `kind@stream` records an event in a subagent's stream.
            kind, _, stream = scripted.partition('@')
            if kind == 'state':
                # The state the run leaves the thread in, for this turn alone.
                state = payload['state']
            elif kind in {'delta', 'reasoning_delta', 'citation', 'error'}:
                recorded.append((kind, payload))
            else:
                event = frame(kind, len(thread['events']) + 1, payload, stream=stream or 'root')
                thread['events'].append(event)
                recorded.append((kind, event))
        thread['state'] = state
        asked = [event for kind, event in recorded if kind == 'request']
        thread['pending'] = asked[-1:] if state == 'waiting' else []
        return self._response(request, thread, recorded, opening=opening)

    def _response(
        self, request: httpx.Request, thread: dict, recorded: list[tuple[str, dict]], *, opening: bool = False
    ) -> httpx.Response:
        headers = self._headers(thread) if opening else {}
        if not opening and request.headers.get('Accept') != 'text/event-stream':
            return httpx.Response(201 if opening else 200, json=self._view(thread), headers=headers)
        content = b''.join(sse(kind, event) for kind, event in recorded)
        if self.close_after is not None:
            content = b''.join(sse(kind, event) for kind, event in recorded[: self.close_after]) + b': stream max\n\n'
            self.close_after = None
        else:
            content += sse('status', self._status(thread))
        return httpx.Response(
            201 if opening else 200, content=content, headers={**headers, 'Content-Type': 'text/event-stream'}
        )

    @staticmethod
    def _headers(thread: dict) -> dict[str, str]:
        return {'Location': f'/v1/chat/threads/{thread["thread_id"]}', 'X-Soev-Thread-Id': thread['thread_id']}

    @staticmethod
    def _status(thread: dict) -> dict:
        return {'state': thread['state'], 'pending': thread.get('pending', []), 'position': len(thread['events'])}

    def _view(self, thread: dict) -> dict:
        return {'thread_id': thread['thread_id'], 'status': self._status(thread), 'events': thread['events']}
