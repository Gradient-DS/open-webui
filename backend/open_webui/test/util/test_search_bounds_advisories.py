"""Bound regex compilation and keep file searches off the event loop."""

import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.tools import builtin, knowledge_fs


@pytest.mark.parametrize('tool', ['chat', 'knowledge'])
@pytest.mark.asyncio
async def test_builtin_grep_runs_in_a_worker_thread(monkeypatch, tool):
    from open_webui.models.files import Files

    event_thread = threading.get_ident()
    observed = []
    file = SimpleNamespace(id='file')

    def grep(*args):
        observed.append(threading.get_ident())
        return 'match'

    monkeypatch.setattr(builtin, '_grep_file_models', grep)
    monkeypatch.setattr(builtin, '_get_accessible_chat_files', AsyncMock(return_value=[('file', file)]))
    monkeypatch.setattr(builtin.Groups, 'get_groups_by_member_id', AsyncMock(return_value=[]))
    monkeypatch.setattr(Files, 'get_file_by_id', AsyncMock(return_value=file))
    monkeypatch.setattr(builtin, '_has_read_access_to_file', AsyncMock(return_value=True))
    kwargs = {'file_id': 'file', '__request__': SimpleNamespace(), '__user__': {'id': 'user'}}
    if tool == 'chat':
        result = await builtin.grep_chat_files('test', __files__=[{'id': 'file'}], **kwargs)
    else:
        result = await builtin.grep_knowledge_files('test', **kwargs)
    assert result == 'match'
    assert observed and observed[0] != event_thread


@pytest.mark.asyncio
async def test_filesystem_grep_compiles_and_matches_in_worker_threads(monkeypatch):
    event_thread = threading.get_ident()
    threads = []

    def compile(*args):
        threads.append(threading.get_ident())

        def matches(line):
            threads.append(threading.get_ident())
            return 'test' in line

        return matches, None

    monkeypatch.setattr(knowledge_fs, 'build_matcher', compile)
    assert await knowledge_fs._kb_grep(['test'], set(), {'id': 'user'}, [], piped_input='test\nother') == '1: test'
    assert threads and event_thread not in threads


def test_pattern_length_is_bounded_before_compilation():
    matches, error = knowledge_fs.build_matcher('x' * 4097)
    assert matches is None and error


def test_nested_repetitions_use_a_memory_bounded_linear_engine(monkeypatch):
    # Stop before compiling a bomb if the bounded engine is ever removed.
    assert hasattr(knowledge_fs, 're2')
    compile = knowledge_fs.re2.compile
    budgets = []

    def bounded(pattern, *, options):
        budgets.append(options.max_mem)
        return compile(pattern, options=options)

    monkeypatch.setattr(knowledge_fs.re2, 'compile', bounded)
    for pattern in ['((((a{40}){40}){40}){40})|x', '((((a{,40}){,40}){,40}){,40})|x']:
        matches, error = knowledge_fs.build_matcher(pattern, use_regex=True)
        if '{40}' in pattern:
            assert matches is None and error
        else:
            # RE2 treats the non-RE2 counted syntax literally, without expansion.
            assert error is None and matches('x')
    assert budgets == [1 << 20, 1 << 20]


def test_ordinary_searches_still_match():
    matches, error = knowledge_fs.build_matcher(r'error|warn', case_insensitive=True)
    assert error is None
    assert matches('Warning: disk full')
    assert not matches('all clear')
