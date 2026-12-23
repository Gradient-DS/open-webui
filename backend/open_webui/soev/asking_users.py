"""Unique users who asked a question, per calendar period, for the usage reports.

Counted from the saved user messages, so past weeks and months are right from the first export.
Deleted and temporary chats are not in there. Only totals leave this module, never a user id.
"""

import datetime as dt
import logging
import threading
import time
from collections.abc import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, distinct, func, select
from sqlalchemy.orm import Session

from open_webui.models.chat_messages import ChatMessage

log = logging.getLogger(__name__)

_AMSTERDAM = ZoneInfo('Europe/Amsterdam')
_WEEKS = 9
_MONTHS = 13
_REFRESH_SECONDS = 15 * 60


def _midnight(day: dt.date) -> int:
    return int(dt.datetime.combine(day, dt.time.min, tzinfo=_AMSTERDAM).timestamp())


def report_periods(now: dt.datetime) -> dict[str, tuple[int, int]]:
    """Period label to its [start, end) in epoch seconds.

    Labels are `2026-W52`, `2026-12`, `last_30d` and `prev_30d` (the 30 days before that); the mail
    job in soev-gitops (`scripts/gebruiksupdate`) reads them by name. The running week and month
    are included. Calendar periods follow Europe/Amsterdam.
    """
    today = now.astimezone(_AMSTERDAM).date()
    periods = {}

    monday = today - dt.timedelta(days=today.weekday())
    for back in range(_WEEKS):
        start = monday - dt.timedelta(weeks=back)
        iso = start.isocalendar()
        periods[f'{iso.year}-W{iso.week:02d}'] = (_midnight(start), _midnight(start + dt.timedelta(weeks=1)))

    start, end = today.replace(day=1), (today.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    for _ in range(_MONTHS):
        periods[f'{start:%Y-%m}'] = (_midnight(start), _midnight(end))
        start, end = (start - dt.timedelta(days=1)).replace(day=1), start

    moment, month = int(now.timestamp()), 30 * 86400
    periods['last_30d'] = (moment - month, moment)
    periods['prev_30d'] = (moment - 2 * month, moment - month)
    return periods


def count_asking_users(db_engine: Engine, now: dt.datetime) -> dict[str, int]:
    with Session(db_engine) as session:
        return {
            label: session.scalar(
                select(func.count(distinct(ChatMessage.user_id))).where(
                    ChatMessage.role == 'user', ChatMessage.created_at >= start, ChatMessage.created_at < end
                )
            )
            or 0
            for label, (start, end) in report_periods(now).items()
        }


def cached_counter(db_engine: Engine) -> Callable[[], dict[str, int]]:
    """A counter that queries at most once per 15 minutes; metrics are exported every 10 seconds.

    A failed refresh keeps the previous counts and waits for the next turn, so a struggling
    database is not queried on every export.
    """
    lock = threading.Lock()
    counts: dict[str, int] = {}
    next_refresh = 0.0

    def current() -> dict[str, int]:
        nonlocal counts, next_refresh
        with lock:
            if time.monotonic() >= next_refresh:
                next_refresh = time.monotonic() + _REFRESH_SECONDS
                try:
                    counts = count_asking_users(db_engine, dt.datetime.now(dt.UTC))
                except Exception:
                    log.warning('Could not count the users who asked a question', exc_info=True)
            return counts

    return current
