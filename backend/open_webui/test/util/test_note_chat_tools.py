"""A chat marked as a note chat gets the note tools only when Notes is on and permitted to the user."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.utils import tools

NOTE_TOOLS = {'search_notes', 'view_note', 'write_note', 'replace_note_content'}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('enabled', 'permitted', 'role', 'offered'),
    [
        (True, True, 'user', True),
        (True, False, 'user', False),
        (False, True, 'user', False),
        (True, False, 'admin', True),
        (False, True, 'admin', False),
    ],
)
async def test_note_chat_tools_follow_the_notes_switch_and_permission(monkeypatch, enabled, permitted, role, offered):
    monkeypatch.setattr(tools.Config, 'get_many', AsyncMock(return_value={'notes.enable': enabled}))
    monkeypatch.setattr(tools.Config, 'get', AsyncMock(return_value={}))
    monkeypatch.setattr(tools, 'has_permission', AsyncMock(return_value=permitted))
    request = SimpleNamespace(state=SimpleNamespace())
    result = await tools.get_builtin_tools(
        request, {'__user__': {'id': 'invented-user', 'role': role}}, is_note_chat=True
    )
    assert bool(NOTE_TOOLS & set(result)) is offered
    assert NOTE_TOOLS <= set(result) or not offered
