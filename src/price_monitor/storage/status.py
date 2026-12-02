"""Marks the processes leave in the database for each other: when the monitor's last round of
checks started and finished, when the daily maintenance ran and the last backup was made, and
when the dashboard told the admins that the monitor had stopped."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from price_monitor.storage.models import ServiceStatus

ROUND_STARTED = "round_started"
ROUND_FINISHED = "round_finished"
# Renewed while a long round keeps saving prices, so it is not taken for a stopped one.
ROUND_PROGRESS = "round_progress"
MAINTENANCE = "maintenance"
BACKUP = "backup"
MONITOR_WARNING = "monitor_warning"
# Held while a process checks prices, so two processes never check at once.
ROUND_LEASE = "round_lease"


def _rows(result: object) -> int:
    return getattr(result, "rowcount", 0) or 0


class StatusRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, name: str) -> datetime | None:
        mark = self._session.get(ServiceStatus, name)
        return None if mark is None else mark.at

    def set(self, name: str, at: datetime) -> None:
        self._session.merge(ServiceStatus(name=name, at=at))

    def clear(self, name: str) -> None:
        mark = self._session.get(ServiceStatus, name)
        if mark is not None:
            self._session.delete(mark)

    # Leases: a mark only one process holds at a time

    def claim(self, name: str, *, now: datetime, free_before: datetime) -> bool:
        """Takes the mark `name` when nobody holds it, or its holder last renewed it before
        `free_before` (it stopped). Atomic: of two processes asking at once, one gets it."""
        dialect = self._session.get_bind().dialect.name
        insert = sqlite_insert if dialect == "sqlite" else postgresql_insert
        # RETURNING, not rowcount: SQLAlchemy 2.1 with psycopg reports -1 rows for this
        # INSERT, which made the lease look taken by someone else on every round.
        created = self._session.execute(
            insert(ServiceStatus)
            .values(name=name, at=now)
            .on_conflict_do_nothing(index_elements=["name"])
            .returning(ServiceStatus.name)
        ).first()
        if created is not None:
            return True
        taken = self._session.execute(
            update(ServiceStatus)
            .where(ServiceStatus.name == name, ServiceStatus.at < free_before)
            .values(at=now)
            .execution_options(synchronize_session=False)
        )
        return _rows(taken) == 1

    def renew(self, name: str, *, held_at: datetime, now: datetime) -> bool:
        """Moves a held mark to `now`; False if someone took it meanwhile."""
        renewed = self._session.execute(
            update(ServiceStatus)
            .where(ServiceStatus.name == name, ServiceStatus.at == held_at)
            .values(at=now)
            .execution_options(synchronize_session=False)
        )
        return _rows(renewed) == 1

    def release(self, name: str, *, held_at: datetime) -> None:
        self._session.execute(
            delete(ServiceStatus)
            .where(ServiceStatus.name == name, ServiceStatus.at == held_at)
            .execution_options(synchronize_session=False)
        )
