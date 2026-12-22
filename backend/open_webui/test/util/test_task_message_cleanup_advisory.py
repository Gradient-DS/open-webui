"""The cleanup of earlier messages for follow-up tasks runs in time linear to the message."""

import ast
import re
import time
from pathlib import Path

import pytest


def _cleanup_pattern() -> str:
    """The pattern background_tasks_handler passes to re.sub, read from the source."""
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'utils/middleware.py').read_text())
    handler = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == 'background_tasks_handler'
    )
    patterns = [
        node.args[0].value
        for node in ast.walk(handler)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'sub'
        and isinstance(node.args[0], ast.Constant)
        and '<details' in node.args[0].value
    ]
    assert len(patterns) == 1
    return patterns[0]


def _clean(content: str) -> str:
    return re.sub(_cleanup_pattern(), '', content, flags=re.S | re.I).strip()


@pytest.mark.parametrize('opener', ['![](', '![', '<details>', '<details '])
def test_repeated_unclosed_openers_are_cleaned_promptly(opener):
    # The earlier pattern rescanned the rest of the message for every opener: seconds at this size.
    content = opener * 20_000
    started = time.monotonic()
    assert _clean(content) == content.strip()
    assert time.monotonic() - started < 2


def test_details_blocks_and_inline_images_are_still_removed():
    content = (
        'Before <details type="reasoning" done="true">\n<summary>Thought</summary>\nhidden\n</details> middle '
        '![a chart](https://example.com/chart.png) after <DETAILS>x</DETAILS>.'
    )
    assert _clean(content) == 'Before  middle  after .'
    assert _clean('![](data:image/png;base64,AAAA)text') == 'text'
    assert _clean('a [link](https://example.com) stays') == 'a [link](https://example.com) stays'
