"""Daily upkeep of the database: compacts old price history, deletes sign-in links, sessions
and invites that can no longer be used, and makes a backup.

The long-running monitor runs it once a day; `price-monitor check` from cron runs it too, so
both ways of running the monitor keep the database in shape."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from price_monitor.config import Settings
from price_monitor.services.backups import BackupError, back_up
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.status import BACKUP, MAINTENANCE, StatusRepository
from price_monitor.storage.users import UserRepository

logger = logging.getLogger(__name__)

MAINTENANCE_EVERY = timedelta(hours=24)
# Alerts this old are deleted: the price history keeps what happened, and the dashboard only
# shows the recent ones.
ALERT_RETENTION = timedelta(days=365)
# Hourly rounds don't start to the second: one that comes a little early still counts.
_SLACK = timedelta(minutes=5)


@dataclass(frozen=True)
class MaintenanceReport:
    compacted: int
    expired_sign_ins: int
    backup: Path | None = None
    backup_error: str | None = None
    old_alerts: int = 0


def run_maintenance_if_due(
    session_factory: sessionmaker[Session], settings: Settings, *, now: datetime | None = None
) -> MaintenanceReport | None:
    """Runs the maintenance if the last one was a day ago or more; None when it was not due."""
    now = now or utcnow()
    with session_factory.begin() as session:
        status = StatusRepository(session)
        last = status.get(MAINTENANCE)
        # Claimed before it runs, atomically, so a second process starting meanwhile skips it.
        claimed = status.claim(MAINTENANCE, now=now, free_before=now - MAINTENANCE_EVERY + _SLACK)
    if not claimed:
        return None
    return run_maintenance(session_factory, settings, now=now, last_run=last)


def run_maintenance(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    now: datetime,
    last_run: datetime | None = None,
) -> MaintenanceReport:
    detail = timedelta(days=settings.history_detail_days)
    # What the last run compacted needs no second look; a day's margin for its edge.
    since = None if last_run is None else last_run - detail - timedelta(days=1)
    with session_factory() as session:
        product_ids = ProductRepository(session).product_ids()
    compacted = 0
    for product_id in product_ids:
        # One product per transaction: the write lock is never held for long, so checks, the
        # bot and the dashboard can write in between.
        try:
            with session_factory.begin() as session:
                compacted += ProductRepository(session).compact_history(
                    before=now - detail, since=since, product_id=product_id
                )
        except Exception:
            # One product (a locked database, say) must not cost the day's cleanup and backup.
            logger.exception("Could not compact the history of product #%d", product_id)
    with session_factory.begin() as session:
        expired = UserRepository(session).delete_expired_sign_ins(now=now)
        old_alerts = ProductRepository(session).delete_old_alerts(
            created_before=now - ALERT_RETENTION
        )
    report = MaintenanceReport(compacted, expired, old_alerts=old_alerts)
    if settings.backup_dir:
        report = _with_backup(report, session_factory, settings, now)
    logger.info(
        "Maintenance: dropped %d repeated price checks, deleted %d expired sign-in links, "
        "sessions and invites and %d alerts over a year old",
        compacted,
        expired,
        old_alerts,
    )
    return report


def _with_backup(
    report: MaintenanceReport,
    session_factory: sessionmaker[Session],
    settings: Settings,
    now: datetime,
) -> MaintenanceReport:
    try:
        path = back_up(
            settings.database_url, Path(settings.backup_dir), keep=settings.backup_keep, now=now
        )
    except BackupError as exc:
        # The dashboard shows admins a backup that is overdue, so this does not go unseen.
        logger.error("Backup failed: %s", exc)
        return replace(report, backup_error=str(exc))
    with session_factory.begin() as session:
        StatusRepository(session).set(BACKUP, now)
    logger.info("Backup written to %s", path)
    return replace(report, backup=path)
