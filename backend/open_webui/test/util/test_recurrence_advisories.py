"""Impossible and whitespace-folded rules cannot block the shared event loop."""

import ast
import asyncio
import datetime as dt
import inspect
import time
from pathlib import Path

import pytest
from open_webui.utils import automations, recurrence


@pytest.mark.parametrize('separator', [' ', '\t', '\n'])
def test_folded_subdaily_rules_are_anchored_near_now(separator):
    now = dt.datetime(2026, 12, 15, 12, 0)
    parse = getattr(automations, '_parse_rule', recurrence._parse_rule)
    rule = parse(f'DTSTART:20000101T000000{separator}RRULE:FREQ=SECONDLY;INTERVAL=1', now)
    assert rule._dtstart >= now - dt.timedelta(seconds=1)


@pytest.mark.asyncio
async def test_impossible_rule_times_out_while_the_event_loop_keeps_serving():
    # Fail before evaluating a hostile rule if evaluation becomes synchronous again.
    assert inspect.iscoroutinefunction(automations.validate_rrule)
    ticks = []
    finished = asyncio.Event()

    async def heartbeat():
        while not finished.is_set():
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)

    pulse = asyncio.create_task(heartbeat())
    started = time.monotonic()
    try:
        with pytest.raises(recurrence.RecurrenceEvaluationTimeout):
            await automations.validate_rrule('FREQ=SECONDLY;BYMONTH=2;BYMONTHDAY=30', tz='UTC')
    finally:
        finished.set()
        await pulse
    assert time.monotonic() - started < 4
    assert len(ticks) > 10


@pytest.mark.asyncio
async def test_normal_rules_still_validate_and_preview():
    assert inspect.iscoroutinefunction(automations.validate_rrule)
    await automations.validate_rrule('FREQ=DAILY', tz='Europe/Amsterdam')
    runs = await automations.next_n_runs_ns('FREQ=DAILY', n=3, tz='Europe/Amsterdam')
    assert len(runs) == 3 and runs == sorted(set(runs))
    assert await automations.rrule_interval_seconds('FREQ=MINUTELY;INTERVAL=5') == 300


@pytest.mark.asyncio
async def test_calendar_uses_the_bounded_validator_and_keeps_frequency_limits():
    from open_webui.models.calendar import validate_calendar_rrule

    with pytest.raises(ValueError):
        await validate_calendar_rrule('FREQ=SECONDLY')
    await validate_calendar_rrule('FREQ=DAILY')


def test_all_legacy_recurrence_calls_are_awaited():
    root = Path(__file__).resolve().parents[2]
    names = {'validate_rrule', 'next_run_ns', 'next_n_runs_ns', 'rrule_interval_seconds'}
    for relative in ['models/automations.py', 'models/calendar.py', 'routers/automations.py', 'tools/builtin.py']:
        tree = ast.parse((root / relative).read_text())
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names:
                assert isinstance(parents[node], ast.Await), (relative, node.lineno)


def _minutely_event_from_1970() -> dict:
    return {'id': 'event', 'start_at': 0, 'end_at': 3_600_000_000_000, 'rrule': 'FREQ=MINUTELY'}


@pytest.mark.asyncio
async def test_calendar_expansion_times_out_while_the_event_loop_keeps_serving():
    from open_webui.utils.calendar import expand_recurring_event

    start_ns = int(dt.datetime(2026, 1, 1).timestamp()) * 1_000_000_000
    end_ns = int(dt.datetime(2026, 2, 1).timestamp()) * 1_000_000_000
    ticks = []
    finished = asyncio.Event()

    async def heartbeat():
        while not finished.is_set():
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)

    pulse = asyncio.create_task(heartbeat())
    started = time.monotonic()
    try:
        with pytest.raises(recurrence.RecurrenceEvaluationTimeout):
            await recurrence.evaluate_recurrence(
                expand_recurring_event, _minutely_event_from_1970(), start_ns, end_ns, 'UTC'
            )
    finally:
        finished.set()
        await pulse
    assert time.monotonic() - started < 4
    assert len(ticks) > 10


@pytest.mark.asyncio
async def test_calendar_expansion_in_a_worker_returns_the_same_instances():
    from open_webui.utils.calendar import expand_recurring_event

    start_ns = int(dt.datetime(2026, 1, 1).timestamp()) * 1_000_000_000
    end_ns = int(dt.datetime(2026, 1, 8).timestamp()) * 1_000_000_000
    event = {'id': 'event', 'start_at': start_ns, 'end_at': start_ns + 3_600_000_000_000, 'rrule': 'FREQ=DAILY'}
    instances = await recurrence.evaluate_recurrence(expand_recurring_event, event, start_ns, end_ns, 'UTC')
    assert instances == expand_recurring_event(event, start_ns, end_ns, tz='UTC')
    assert len(instances) == 7


def test_calendar_range_route_never_expands_on_the_event_loop():
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'routers/calendar.py').read_text())
    calls = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'expand_recurring_event'
    ]
    assert calls == []
