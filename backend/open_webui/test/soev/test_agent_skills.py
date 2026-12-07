"""A turn names the assistant's skill folder in `input.skills` only while the sandbox is on, and explains refusals."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.models.models import ModelMeta, ModelModel, ModelParams
from open_webui.soev import sandbox_files
from open_webui.utils import agent_v2

SKILL = {'key': 'owui-assistant-skills-helper', 'name': 'contract-checker', 'description': 'Checks invented contracts'}


def assistant(base_model_id: str | None = 'llm') -> ModelModel:
    return ModelModel(
        id='helper',
        user_id='bob',
        base_model_id=base_model_id,
        name='Contract Checker',
        params=ModelParams(),
        meta=ModelMeta(description='Checks invented contracts'),
        is_active=True,
        created_at=1,
        updated_at=1,
    )


def tools(sandbox: str | None) -> dict:
    return {'tools': {'web_search': 'off', **({sandbox_files.SANDBOX_TOOL: sandbox} if sandbox else {})}}


@pytest.fixture
def turn(monkeypatch):
    selection = AsyncMock(return_value=SKILL)
    monkeypatch.setattr(agent_v2.assistant_skills, 'selection', selection)
    monkeypatch.setattr(agent_v2.Models, 'get_model_by_id', AsyncMock(return_value=assistant()))
    return SimpleNamespace(
        metadata={'model_id': 'invented-llm', 'assistant_id': 'helper'},
        client=object(),
        as_user='owui:user:dana',
        selection=selection,
    )


@pytest.mark.asyncio
async def test_a_sandbox_turn_with_an_assistant_names_its_folder_read_as_the_user(turn):
    assert await agent_v2._skills(turn, tools('auto')) == [SKILL]
    agent_v2.Models.get_model_by_id.assert_awaited_once_with('helper')
    assert turn.selection.await_args.kwargs == {'client': turn.client, 'as_user': 'owui:user:dana'}


@pytest.mark.asyncio
@pytest.mark.parametrize('sandbox', ['off', None])
async def test_without_the_sandbox_no_skill_is_sent_nor_looked_up(turn, sandbox):
    assert await agent_v2._skills(turn, tools(sandbox)) == []
    turn.selection.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_model_that_is_no_assistant_or_a_folder_the_user_cannot_read_sends_nothing(turn, monkeypatch):
    monkeypatch.setattr(agent_v2.Models, 'get_model_by_id', AsyncMock(return_value=assistant(base_model_id=None)))
    assert await agent_v2._skills(turn, tools('auto')) == []
    turn.selection.assert_not_awaited()
    monkeypatch.setattr(agent_v2.Models, 'get_model_by_id', AsyncMock(return_value=assistant()))
    turn.selection.return_value = None
    assert await agent_v2._skills(turn, tools('auto')) == []


@pytest.mark.parametrize(
    ('code', 'constraint', 'language', 'expected'),
    [
        ('invalid_field', 'chat:skills_unavailable', 'en-US', 'skill files of this assistant are unavailable'),
        ('invalid_field', 'chat:skills_unavailable', 'nl-NL', 'skillbestanden van deze assistent zijn niet'),
        ('failed', 'chat:skill_install_failed', 'en-US', 'could not be installed in the sandbox (SKILL.md)'),
        ('failed', 'chat:skill_install_failed', 'nl-NL', 'niet in de sandbox worden geïnstalleerd (SKILL.md)'),
    ],
)
def test_a_skill_refusal_or_failed_install_says_what_to_do(code, constraint, language, expected):
    message = agent_v2._error(code, constraint=constraint, detail='SKILL.md', language=language)['error']['message']
    assert expected in message
    assert 'Workspace' in message or 'Werkruimte' in message


def test_another_failed_step_keeps_the_generic_failure():
    message = agent_v2._error('failed', constraint='chat:tool_sources', detail='Fictional', language='en-US')
    assert message == agent_v2._error('failed', language='en-US')
