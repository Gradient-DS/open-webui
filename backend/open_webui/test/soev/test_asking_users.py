import datetime as dt

import pytest
from fastapi import FastAPI
from open_webui.models.chat_messages import ChatMessage
from open_webui.soev import asking_users
from open_webui.utils.telemetry import metrics as telemetry
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

NOW = dt.datetime(2026, 12, 28, 7, 0, tzinfo=dt.UTC)  # Monday 08:00 in Amsterdam


def _epoch(*args) -> int:
    return int(dt.datetime(*args, tzinfo=dt.UTC).timestamp())


@pytest.fixture
def engine():
    engine = create_engine('sqlite://')
    ChatMessage.__table__.create(engine)
    return engine


def _ask(engine, *messages):
    with Session(engine) as session:
        for user, at, role in messages:
            session.add(
                ChatMessage(
                    id=f'{user}-{at}-{role}', chat_id='c', user_id=user, role=role, created_at=at, updated_at=at
                )
            )
        session.commit()


def test_periods_follow_the_amsterdam_calendar():
    periods = asking_users.report_periods(NOW)
    assert periods['2026-W52'] == (_epoch(2026, 12, 20, 23), _epoch(2026, 12, 27, 23))
    assert periods['2026-10'] == (_epoch(2026, 9, 30, 22), _epoch(2026, 10, 31, 23))  # the clocks go back
    assert '2026-W53' in periods and '2025-12' in periods
    assert periods['prev_30d'][1] == periods['last_30d'][0]
    # Consecutive periods share their edge: nobody falls between two months or weeks.
    for kind in ('W', None):
        edges = sorted(v for k, v in periods.items() if '30d' not in k and ('W' in k) == (kind == 'W'))
        assert all(a[1] == b[0] for a, b in zip(edges, edges[1:]))


def test_week_label_uses_the_iso_year():
    periods = asking_users.report_periods(dt.datetime(2027, 1, 2, 12, 0, tzinfo=dt.UTC))
    assert '2026-W53' in periods and '2027-01' in periods


def test_a_user_counts_once_per_period_and_only_for_questions(engine):
    _ask(
        engine,
        ('a', _epoch(2026, 12, 22, 9), 'user'),
        ('a', _epoch(2026, 12, 23, 9), 'user'),
        ('b', _epoch(2026, 12, 27, 22, 59), 'user'),  # the last minute of week 52
        ('c', _epoch(2026, 12, 27, 23), 'user'),  # the first of week 53
        ('d', _epoch(2026, 12, 22, 9), 'assistant'),
        ('e', _epoch(2026, 11, 10, 9), 'user'),
    )
    counts = asking_users.count_asking_users(engine, NOW)
    assert (counts['2026-W52'], counts['2026-W53'], counts['2026-W51']) == (2, 1, 0)
    assert (counts['2026-12'], counts['2026-11'], counts['2026-10']) == (3, 1, 0)
    assert (counts['last_30d'], counts['prev_30d']) == (3, 1)


def test_counts_are_cached_and_survive_a_failing_database(engine, monkeypatch):
    clock, calls = [1000.0], []

    def count(*_):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError('database is down')
        return {'last_30d': len(calls)}

    monkeypatch.setattr(asking_users.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(asking_users, 'count_asking_users', count)
    current = asking_users.cached_counter(engine)
    assert current() == current() == {'last_30d': 1}
    clock[0] += asking_users._REFRESH_SECONDS
    assert current() == current() == {'last_30d': 1}
    assert len(calls) == 2
    clock[0] += asking_users._REFRESH_SECONDS
    assert current() == {'last_30d': 3}


def test_the_metric_carries_only_the_period(engine, monkeypatch):
    now = int(dt.datetime.now(dt.UTC).timestamp())
    _ask(engine, ('a', now - 60, 'user'))
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    monkeypatch.setattr(telemetry, '_build_meter_provider', lambda _: provider)
    monkeypatch.setattr(telemetry.metrics, 'set_meter_provider', lambda _: None)
    monkeypatch.setattr(telemetry.metrics, 'get_meter', provider.get_meter)
    telemetry.setup_metrics(FastAPI(), None, engine)
    points = [
        point
        for resource in reader.get_metrics_data().resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == 'webui.users.asked'
        for point in metric.data.data_points
    ]
    assert {p.attributes['period']: p.value for p in points}['last_30d'] == 1
    assert all(set(p.attributes) == {'period'} for p in points)
