"""Repeating calendar events are expanded off the event loop, within a time limit (GHSA-2r6p-wf9r-6px4)."""

from __future__ import annotations

import ast
import asyncio
import datetime as dt
import time
from pathlib import Path

import pytest

from open_webui.utils import calendar
from open_webui.utils.calendar import expand_recurring_event


def _minutely_event_from_1970() -> dict:
    return {'id': 'event', 'start_at': 0, 'end_at': 3_600_000_000_000, 'rrule': 'FREQ=MINUTELY'}


@pytest.mark.asyncio
async def test_calendar_expansion_times_out_while_the_event_loop_keeps_serving():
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
        with pytest.raises(calendar.RecurrenceEvaluationTimeout):
            await calendar.evaluate_recurrence(
                expand_recurring_event, _minutely_event_from_1970(), start_ns, end_ns, 'UTC'
            )
    finally:
        finished.set()
        await pulse
    assert time.monotonic() - started < 4
    assert len(ticks) > 10


@pytest.mark.asyncio
async def test_calendar_expansion_in_a_worker_returns_the_same_instances():
    start_ns = int(dt.datetime(2026, 1, 1).timestamp()) * 1_000_000_000
    end_ns = int(dt.datetime(2026, 1, 8).timestamp()) * 1_000_000_000
    event = {'id': 'event', 'start_at': start_ns, 'end_at': start_ns + 3_600_000_000_000, 'rrule': 'FREQ=DAILY'}
    instances = await calendar.evaluate_recurrence(expand_recurring_event, event, start_ns, end_ns, 'UTC')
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


def test_the_expansion_module_stays_light_for_the_worker_process():
    tree = ast.parse(Path(calendar.__file__).read_text())
    imported = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not [module for module in imported if module and module.startswith('open_webui')]
