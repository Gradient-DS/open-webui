"""[Claude] The question the agent asks before a tool call that changes data, as Open WebUI shows it (GRA-892).

The agent asks with a `request` event of kind `approval` holding the whole call; the thread then `waiting` lists
it, whole, in `status.pending`. Open WebUI shows it as a card on the assistant message, and the answer is exactly
`{"answering": "<the request's id>", "input": {"approve": true|false}}`. The request carries no words of its own
(`about` is null, decision 79) and no server name: the card names the server and the tool by matching the called
name against the MCP groups soev-api gave the turn (`tool_sources` in the turn's opening input), as
`<group>_<tool name>`, since a group's short name may itself hold underscores.
"""

from typing import Any

APPROVAL = 'approval'
#: The thread state while a question waits for its answer.
WAITING = 'waiting'


def is_answer(value: Any) -> bool:
    """Whether an input's value answers an approval question: exactly a yes or a no."""
    return isinstance(value, dict) and set(value) == {'approve'} and type(value['approve']) is bool


def offered_tools(turn_input: Any) -> dict[str, dict[str, Any]]:
    """The MCP tools a turn offered, by the name the model calls them: the group's short name, `_`, the tool's.

    Each holds the server's id (`source`), its short name (`server`), the server's own name for the tool
    (`tool`), the tool's description and whether the agent asks before it runs it (`asks`: every tool its server
    did not label read-only)."""
    tools: dict[str, dict[str, Any]] = {}
    groups = turn_input.get('tool_sources') if isinstance(turn_input, dict) else None
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict) or group.get('kind') != 'mcp' or not isinstance(group.get('group'), str):
            continue
        for tool in group.get('tools') if isinstance(group.get('tools'), list) else []:
            if not isinstance(tool, dict) or not isinstance(tool.get('name'), str):
                continue
            tools[f'{group["group"]}_{tool["name"]}'] = {
                'source': group['source'] if isinstance(group.get('source'), str) else None,
                'server': group['group'],
                'tool': tool['server_name'] if isinstance(tool.get('server_name'), str) else tool['name'],
                'description': tool['description'] if isinstance(tool.get('description'), str) else '',
                'asks': tool.get('read_only_hint') is not True,
            }
    return tools


def asked_call(frame: Any) -> dict[str, Any] | None:
    """The call a request frame asks to allow, `{id, name, arguments}`; None for any other frame."""
    if not isinstance(frame, dict) or frame.get('type') != 'request':
        return None
    payload = frame.get('payload')
    call = payload.get('call') if isinstance(payload, dict) and payload.get('kind') == APPROVAL else None
    if not isinstance(call, dict) or not isinstance(call.get('id'), str) or not isinstance(call.get('name'), str):
        return None
    arguments = call.get('arguments')
    return {'id': call['id'], 'name': call['name'], 'arguments': arguments if isinstance(arguments, dict) else {}}


def _named(call: dict[str, Any], tools: dict[str, dict[str, Any]]) -> dict[str, Any]:
    offered = tools.get(call['name']) or {}
    return {
        'call': call,
        'source': offered.get('source'),
        'server': offered.get('server'),
        'tool': offered.get('tool') or call['name'],
        'description': offered.get('description') or '',
    }


def output_calls(events: list[dict[str, Any]]) -> list[Any]:
    """The tool calls of the last model output on a thread's root stream: the calls the agent is working through."""
    outputs = [event for event in events if event.get('type') == 'model_output' and event.get('stream') == 'root']
    calls = ((outputs[-1].get('payload') or {}).get('tool_calls') if outputs else None) or []
    return calls if isinstance(calls, list) else []


def _later(call: dict[str, Any], calls: list[Any] | None, tools: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The calls the agent asks about after `call`: those listed behind it in the same model output whose tool is
    one of the turn's MCP tools that its server did not label read-only."""
    listed = [
        {'id': each['id'], 'name': each['name'], 'arguments': each.get('arguments')}
        for each in calls or []
        if isinstance(each, dict) and isinstance(each.get('id'), str) and isinstance(each.get('name'), str)
    ]
    at = next((index for index, each in enumerate(listed) if each['id'] == call['id']), None)
    if at is None:
        return []
    return [
        _named({**each, 'arguments': each['arguments'] if isinstance(each['arguments'], dict) else {}}, tools)
        for each in listed[at + 1 :]
        if (tools.get(each['name']) or {}).get('asks') is True
    ]


def card(frame: Any, tools: dict[str, dict[str, Any]], calls: list[Any] | None = None) -> dict[str, Any] | None:
    """The card for a waiting request frame that asks to allow a tool call; None for any other request.

    `id` is what the answer names in `answering`; `call` is the call exactly as it runs after a yes. `server` and
    `source` are null when the called name matches none of the turn's MCP tools; `tool` is then the called name.
    `also` lists the calls the agent asks about next, named the same way: `calls` are the tool calls of the model
    output that holds the asked call. The card shows them so one yes can cover them all; each still gets its own
    question and its own answer."""
    call = asked_call(frame)
    if call is None or not isinstance(frame.get('id'), str):
        return None
    return {'id': frame['id'], **_named(call, tools), 'also': _later(call, calls, tools)}


def waiting_card(
    status: Any, tools: dict[str, dict[str, Any]], calls: list[Any] | None = None
) -> dict[str, Any] | None:
    """The card a thread's status asks the user to answer: the first approval request it lists while it waits.

    The agent asks about one call at a time (decision 67), so a waiting thread lists at most one."""
    if not isinstance(status, dict) or status.get('state') != WAITING or not isinstance(status.get('pending'), list):
        return None
    return next((found for frame in status['pending'] if (found := card(frame, tools, calls)) is not None), None)


def opening_input(events: list[dict[str, Any]], before: int | None = None) -> dict[str, Any] | None:
    """The root input that opened the turn a thread is in (before position `before`): the last input that is not
    an answer to a question. A cancel names its position; its value holds the turn's `tool_sources`."""
    inputs = [
        event
        for event in events
        if event.get('type') == 'input'
        and event.get('stream') == 'root'
        and (before is None or event.get('position', 0) < before)
        and not is_answer((event.get('payload') or {}).get('payload'))
    ]
    return inputs[-1] if inputs else None


def outcomes(events: list[dict[str, Any]], status: Any = None) -> dict[str, dict[str, Any]]:
    """What became of each call the agent asked about, by call id, read from a thread's root events in order.

    `phase` is `waiting` (the thread still waits on it), `declined`, `stopped` (the turn was cancelled before an
    answer), `running` (a yes, its result not recorded), `done`, `failed` or `unknown` (sent, no answer arrived).
    `name` and `arguments` are the call's; `error` is a refusal's text."""
    found: dict[str, dict[str, Any]] = {}
    asked: dict[int, str] = {}
    intents: dict[int, str] = {}
    open_call: str | None = None
    for event in sorted(events, key=lambda event: event.get('position', 0)):
        if event.get('stream') != 'root':
            continue
        kind, payload = event.get('type'), event.get('payload') or {}
        if kind == 'request' and (call := asked_call(event)) is not None:
            asked[event.get('seq', -1)] = call['id']
            found[call['id']] = {'phase': 'asked', 'name': call['name'], 'arguments': call['arguments']}
            open_call = call['id']
        elif kind == 'input' and open_call is not None and is_answer(payload.get('payload')):
            found[open_call]['phase'] = 'approved' if payload['payload']['approve'] else 'declined'
            open_call = None
        elif kind == 'cancelled' and open_call is not None:
            found[open_call]['phase'] = 'stopped'
            open_call = None
        elif kind == 'effect_intent' and (call_id := asked.get(payload.get('request_seq'))) in found:
            intents[event.get('seq', -1)] = call_id
            found[call_id]['phase'] = 'running'
        elif kind == 'effect_result' and (call_id := intents.get(payload.get('intent_seq'))) in found:
            if payload.get('unknown') is True:
                found[call_id]['phase'] = 'unknown'
            elif payload.get('error') is not None:
                found[call_id].update(phase='failed', error=payload['error'])
            else:
                found[call_id]['phase'] = 'done'
    pending = {call['id'] for frame in _pending(status) if (call := asked_call(frame)) is not None}
    for call_id, outcome in found.items():
        if outcome['phase'] == 'approved':
            outcome['phase'] = 'running'
        elif outcome['phase'] == 'asked':
            # Without the thread's status the question is taken to wait. One it no longer waits on, without an
            # answer recorded, ended with its turn: nothing ran.
            outcome['phase'] = 'waiting' if status is None or call_id in pending else 'stopped'
    return found


def _pending(status: Any) -> list[Any]:
    if not isinstance(status, dict) or status.get('state') != WAITING or not isinstance(status.get('pending'), list):
        return []
    return status['pending']
