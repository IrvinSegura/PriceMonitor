"""Notices a monitor that stopped or hung, from outside it.

The monitor marks the start and end of each round of checks in the database. When the last
mark is too old, the dashboard shows the admins a warning, tells them once in Telegram (and
again when it is back), and `price-monitor health` fails, for container health checks. Docker
restarts a process that exits, but one that hangs would otherwise go unnoticed."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from price_monitor.config import Settings
from price_monitor.i18n import gettext as _
from price_monitor.i18n import use_language
from price_monitor.services.notifications import SendTo, notify_chats
from price_monitor.storage.models import utcnow
from price_monitor.storage.status import (
    BACKUP,
    MAINTENANCE,
    MONITOR_WARNING,
    ROUND_FINISHED,
    ROUND_PROGRESS,
    ROUND_STARTED,
    StatusRepository,
)
from price_monitor.storage.users import UserRepository

logger = logging.getLogger(__name__)

WATCH_EVERY = timedelta(minutes=5)
# A daily backup this late is a failing one.
BACKUP_OVERDUE_AFTER = timedelta(hours=48)


@dataclass(frozen=True)
class MonitorHealth:
    last_round: datetime | None  # the latest round start or end; None before the first round
    stale: bool
    last_backup: datetime | None
    backup_overdue: bool


def stale_after(check_interval_minutes: int) -> timedelta:
    """Two missed rounds, and never less than half an hour of slack for a slow one."""
    return timedelta(minutes=max(2 * check_interval_minutes, check_interval_minutes + 30))


def monitor_health(
    session_factory: sessionmaker[Session], settings: Settings, *, now: datetime
) -> MonitorHealth:
    with session_factory() as session:
        status = StatusRepository(session)
        marks = [status.get(name) for name in (ROUND_STARTED, ROUND_PROGRESS, ROUND_FINISHED)]
        maintenance = status.get(MAINTENANCE)
        last_backup = status.get(BACKUP)
    last_round = max((mark for mark in marks if mark is not None), default=None)
    stale = last_round is not None and now - last_round > stale_after(
        settings.check_interval_minutes
    )
    # Before the first maintenance no backup was due yet. Once a backup was made, also by
    # another process like the Docker `backup` service, an old one means they stopped.
    maintained = maintenance is not None and now - maintenance >= timedelta(minutes=10)
    backup_overdue = _overdue(
        last_backup, expected=bool(settings.backup_dir) and maintained, now=now
    )
    return MonitorHealth(last_round, stale, last_backup, backup_overdue)


def _overdue(last: datetime | None, *, expected: bool, now: datetime) -> bool:
    if last is None:
        return expected
    return now - last > BACKUP_OVERDUE_AFTER


def _record_change(
    session_factory: sessionmaker[Session], settings: Settings, now: datetime
) -> tuple[MonitorHealth, list[str]] | None:
    """Records that the monitor stopped or is back, and returns the admins to tell; None when
    nothing changed since the last look (or it never ran: nothing has stopped)."""
    health = monitor_health(session_factory, settings, now=now)
    if health.last_round is None:
        return None
    with session_factory.begin() as session:
        status = StatusRepository(session)
        warned = status.get(MONITOR_WARNING) is not None
        if health.stale == warned:
            return None
        if health.stale:
            status.set(MONITOR_WARNING, now)
        else:
            status.clear(MONITOR_WARNING)
        return health, UserRepository(session).admin_chats()


async def check_monitor(
    session_factory: sessionmaker[Session], settings: Settings, send: SendTo, *, now: datetime
) -> None:
    """Tells the admins in Telegram when the monitor stops, once, and when it is back."""
    # The database work runs in a worker thread: the dashboard's pages share this event loop.
    change = await asyncio.to_thread(_record_change, session_factory, settings, now)
    if change is None:
        return
    health, chats = change
    when = f"{health.last_round:%Y-%m-%d %H:%M}"
    with use_language(settings.bot_language):
        if health.stale:
            text = "\n".join(
                [
                    "⚠️ " + _("<b>The price monitor stopped</b>"),
                    _(
                        "Its last round of checks was at {when} UTC. No prices are checked and "
                        "no alerts are sent until it runs again: restart it (price-monitor run, "
                        "or the monitor container).",
                        when=when,
                    ),
                ]
            )
        else:
            text = "\n".join(
                [
                    "✅ " + _("<b>The price monitor is running again</b>"),
                    _("Its last round of checks was at {when} UTC.", when=when),
                ]
            )
    await notify_chats(send, chats, text, about="the monitor")


async def watch_monitor(
    session_factory: sessionmaker[Session],
    settings: Settings,
    send: SendTo,
    *,
    every: timedelta = WATCH_EVERY,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Checks on the monitor every few minutes until cancelled."""
    while True:
        await sleep(every.total_seconds())
        try:
            await check_monitor(session_factory, settings, send, now=utcnow())
        except Exception:
            logger.exception("Could not check on the price monitor")
