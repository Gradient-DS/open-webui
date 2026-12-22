"""A deeply nested chat variable value stays text and never breaks the schema of a model."""

import pytest
from open_webui.utils.chat_variables import MAX_JSON_VALUE_DEPTH, get_chat_variables_schema, parse_json_value


def nested(depth: int) -> str:
    return '[' * depth + ']' * depth


@pytest.mark.parametrize('depth', [MAX_JSON_VALUE_DEPTH + 1, 5_000, 200_000])
def test_too_deep_values_are_kept_as_text(depth):
    value = nested(depth)
    assert parse_json_value(value) == value


def test_schema_is_built_for_a_prompt_with_a_too_deep_default():
    value = nested(5_000)
    schema = get_chat_variables_schema(f'{{{{ chat.variables.topic | text:default={value} }}}}')
    assert schema == {'fields': [{'key': 'topic', 'type': 'text', 'default': value, 'required': False}]}


def test_ordinary_lists_are_still_parsed():
    assert parse_json_value('["a", "b"]') == ['a', 'b']
    assert parse_json_value(nested(MAX_JSON_VALUE_DEPTH)) != nested(MAX_JSON_VALUE_DEPTH)
