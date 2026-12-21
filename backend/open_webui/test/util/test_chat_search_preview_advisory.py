"""Chat search uses a bounded number of words and builds its previews off the event loop."""

import itertools
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.models.chats import chat_search_terms
from open_webui.routers import chats as chats_router
from open_webui.routers.chats import chat_search_snippet

MANY_WORDS = ' '.join(f'w{index}' for index in range(1000))


def _reference_snippet(chat: dict, search_text: str, max_length: int = 200) -> str | None:
    """The preview as it was built before: one scan of every message per search word."""
    messages = chat['history']['messages'].values()
    for needle in list(dict.fromkeys([search_text, *chat_search_terms(search_text)])):
        for message in messages:
            content = message['content']
            index = content.lower().find(needle)
            if index == -1:
                continue
            start = max(index - max_length // 2, 0)
            end = min(start + max_length, len(content))
            if index + len(needle) > end:
                end = min(index + len(needle), len(content))
                start = max(end - max_length, 0)
            snippet = ' '.join(content[start:end].split())
            return f'{"..." if start else ""}{snippet}{"..." if end < len(content) else ""}'
    return None


def _chat(*contents: str) -> dict:
    return {'history': {'messages': {str(index): {'content': content} for index, content in enumerate(contents)}}}


def test_search_uses_at_most_twelve_distinct_words():
    assert chat_search_terms(MANY_WORDS) == [f'w{index}' for index in range(12)]
    assert chat_search_terms('b a b A c') == ['b', 'a', 'c']


def test_many_words_over_long_chats_without_a_match_return_promptly():
    # A title-only match scans everything: about 15 MB here, once per word (seconds) before the fix.
    chats = [_chat(*['.' * 5_000] * 100) for _ in range(30)]
    started = time.monotonic()
    assert [chat_search_snippet(chat, MANY_WORDS) for chat in chats] == [None] * 30
    assert time.monotonic() - started < 1


def test_the_preview_is_the_one_the_word_by_word_scan_gave():
    fragments = ['Alpha beta', 'gamma ALPHA', 'beta gamma delta', 'nothing here', 'x' * 300 + ' delta alpha']
    queries = ['alpha', 'beta gamma', 'delta alpha', 'gamma missing', 'missing', 'alpha beta gamma delta']
    for size in (1, 2, 3):
        for contents in itertools.permutations(fragments, size):
            chat = _chat(*contents)
            for query in queries:
                assert chat_search_snippet(chat, query) == _reference_snippet(chat, query), (contents, query)


@pytest.mark.asyncio
async def test_the_search_route_builds_previews_in_a_worker_thread(monkeypatch):
    event_thread = threading.get_ident()
    observed = []

    def snippet(chat, search_text):
        observed.append(threading.get_ident())
        return 'preview'

    rows = [
        SimpleNamespace(id=str(index), title='t', updated_at=1, created_at=1, last_read_at=None, chat=_chat('hello'))
        for index in range(3)
    ]
    monkeypatch.setattr(chats_router, 'chat_search_snippet', snippet)
    monkeypatch.setattr(
        chats_router.Chats, 'get_chats_by_user_id_and_search_text', AsyncMock(return_value=rows), raising=True
    )
    monkeypatch.setattr(
        chats_router, 'add_active_state_to_chat_list', AsyncMock(side_effect=lambda request, chats: chats)
    )
    result = await chats_router.search_user_chats(
        SimpleNamespace(), text='hello', page=1, user=SimpleNamespace(id='user'), db=None
    )
    assert [chat.snippet for chat in result] == ['preview'] * 3
    assert len(observed) == 3 and event_thread not in observed
