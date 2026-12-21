"""The SQLite LIKE replacement matches in bounded time whatever the pattern's shape."""

import itertools
import re
import sqlite3
import time

import pytest
from open_webui.internal import db

pytestmark = pytest.mark.skipif(not hasattr(db, '_apply_sqlite_pragmas'), reason='SQLite backend only')


@pytest.fixture
def connection(monkeypatch):
    monkeypatch.setattr(db, 'DATABASE_ENABLE_SQLITE_WAL', False)
    connection = sqlite3.connect(':memory:')
    db._apply_sqlite_pragmas(connection)
    connection.execute('CREATE TABLE t (value TEXT)')
    yield connection
    connection.close()


def _like(connection, pattern: str, value: str, escape: str | None = None) -> bool:
    connection.execute('DELETE FROM t')
    connection.execute('INSERT INTO t VALUES (?)', (value,))
    sql = 'SELECT count(*) FROM t WHERE value LIKE ?' + (' ESCAPE ?' if escape else '')
    return connection.execute(sql, (pattern, escape) if escape else (pattern,)).fetchone()[0] == 1


def _reference(pattern: str, value: str) -> bool:
    regex = ''.join('.*' if char == '%' else '.' if char == '_' else re.escape(char) for char in pattern.lower())
    return re.compile(regex, re.DOTALL).fullmatch(value.lower()) is not None


def test_many_wildcards_against_a_long_non_matching_value_return_promptly(connection):
    # The pattern translation used before took about 37 times longer per extra wildcard.
    started = time.monotonic()
    assert _like(connection, '%' + 'a%' * 24 + 'b', 'a' * 200) is False
    assert _like(connection, '%' + 'a%' * 24, 'a' * 200) is True
    assert time.monotonic() - started < 2


def test_matches_agree_with_plain_like_semantics(connection):
    values = [''.join(chars) for size in range(5) for chars in itertools.product('ab', repeat=size)]
    patterns = [''.join(chars) for size in range(4) for chars in itertools.product('ab%_', repeat=size)]
    for pattern in patterns:
        for value in values:
            assert _like(connection, pattern, value) is _reference(pattern, value), (pattern, value)


def test_case_folding_escape_and_newlines_still_work(connection):
    assert _like(connection, '%ÉCOLE%', 'une école') is True
    assert _like(connection, '50\\%%', '50% off', escape='\\') is True
    assert _like(connection, '50\\%%', '500 off', escape='\\') is False
    assert _like(connection, 'a%b', 'a\nb') is True
    assert _like(connection, 'a_b', 'ab') is False
