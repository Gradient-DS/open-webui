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
        ('invalid_field', 'chat:skills', 'en-US', "could not accept this assistant's skill files"),
        ('invalid_field', 'chat:skills', 'nl-NL', 'kon de skillbestanden van deze assistent niet accepteren'),
        ('chunking_mode_mismatch', 'skills:chunking', 'en-US', 'stored in the wrong kind of collection'),
        ('chunking_mode_mismatch', 'skills:chunking', 'nl-NL', 'in het verkeerde soort verzameling'),
        ('chunking_mode_mismatch', 'knowledge:chunking_none', 'en-US', 'only stores files and cannot be searched'),
        ('chunking_mode_mismatch', 'knowledge:chunking_none', 'nl-NL', 'bewaart alleen bestanden'),
    ],
)
def test_a_skill_or_store_only_refusal_says_what_to_do(code, constraint, language, expected):
    message = agent_v2._error(code, constraint=constraint, language=language)['error']['message']
    assert expected in message


def test_another_code_keeps_its_generic_text():
    message = agent_v2._error('failed', constraint='chat:skills', language='en-US')
    assert message == agent_v2._error('failed', language='en-US')
