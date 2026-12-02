"""The round lease: which process checks prices right now.

Another process (a manual `check`, a second `run`) may be checking prices too. The one that
holds the lease goes on, and renews it from a background task; one that stopped without
letting go of it loses it after ROUND_LEASE_TIMEOUT. Every save renews it in its own
transaction, so a process that lost it never stores a price or an alert twice."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import AsyncIterator, Iterator
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from price_monitor.storage.models import utcnow
from price_monitor.storage.status import ROUND_LEASE, ROUND_PROGRESS, StatusRepository

logger = logging.getLogger(__name__)

ROUND_LEASE_TIMEOUT = timedelta(minutes=10)
RENEW_SECONDS = 60.0
# A check someone asked for waits this long for the other process before giving up.
WAIT_SECONDS = 120.0
POLL_SECONDS = 2.0


class LeaseLostError(Exception):
    """Another process took the round lease over before this one saved a product."""


class RoundLease:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        # When this process last took or renewed the lease; None while it holds none.
        self._held_at: datetime | None = None
        # Renewals (background task) and saves (worker threads) both move `_held_at`: one at
        # a time, or one would find the lease moved by the other and take it for lost.
        self._guard = threading.Lock()
        # Set when another process took the lease over: this one stops saving and alerting.
        self._lost = False

    @property
    def lost(self) -> bool:
        return self._lost

    @property
    def held_at(self) -> datetime | None:
        return self._held_at

    async def take(self, *, wait: bool) -> bool:
        """Takes the lease; with `wait`, polls for up to WAIT_SECONDS while another holds it."""
        deadline = time.monotonic() + (WAIT_SECONDS if wait else 0.0)
        while True:
            now = utcnow()
            if await asyncio.to_thread(self._claim, now):
                self._held_at, self._lost = now, False
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(POLL_SECONDS)

    def _claim(self, now: datetime) -> bool:
        with self._session_factory.begin() as session:
            return StatusRepository(session).claim(
                ROUND_LEASE, now=now, free_before=now - ROUND_LEASE_TIMEOUT
            )

    def renew(self, *, mark_progress: bool = False) -> bool:
        """Moves the lease to now; False once another process holds it. With `mark_progress`,
        also marks the round's progress for the dashboard's watchdog."""
        with self._guard:
            if self._held_at is None:
                return not self._lost
            now = utcnow()
            with self._session_factory.begin() as session:
                status = StatusRepository(session)
                renewed = status.renew(ROUND_LEASE, held_at=self._held_at, now=now)
                if renewed and mark_progress:
                    status.set(ROUND_PROGRESS, now)
            if renewed:
                self._held_at = now
            else:
                self._lose()
            return renewed

    @contextlib.contextmanager
    def transaction(self) -> Iterator[tuple[Session, datetime]]:
        """A transaction that renews the lease in its own commit, with the time it is saved
        at. Raises LeaseLostError, before anything is written, once another process holds it."""
        with self._guard:
            now = utcnow()
            held_at = self._held_at
            if held_at is None and self._lost:
                raise LeaseLostError
            with self._session_factory.begin() as session:
                if held_at is not None and not StatusRepository(session).renew(
                    ROUND_LEASE, held_at=held_at, now=now
                ):
                    self._lose()
                    raise LeaseLostError
                yield session, now
            if held_at is not None:
                self._held_at = now

    def _lose(self) -> None:
        # Going on would save the same prices and send the same alerts twice.
        logger.warning("The round lease was taken over by another process; stopping this round")
        self._held_at, self._lost = None, True

    @contextlib.asynccontextmanager
    async def kept(self, *, mark_progress: bool = False) -> AsyncIterator[None]:
        """Renews the lease every RENEW_SECONDS while the body runs, so slow downloads or a
        slow Telegram never let it lapse for another process to take. With `mark_progress`
        (scheduled rounds; manual checks leave no marks), each renewal marks the progress."""
        stop = asyncio.Event()
        task = asyncio.create_task(self._keep(stop, mark_progress))
        try:
            yield
        finally:
            # Not cancelled: a renewal already in its worker thread would go on after the
            # lease is released, and hold it again for ROUND_LEASE_TIMEOUT.
            stop.set()
            await task

    async def _keep(self, stop: asyncio.Event, mark_progress: bool) -> None:
        while not self._lost:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), RENEW_SECONDS)
            if stop.is_set():
                return
            try:
                await asyncio.to_thread(self.renew, mark_progress=mark_progress)
            except Exception:
                # The database may be busy for a moment; the next renewal tries again.
                logger.exception("Could not renew the round lease")

    async def release(self) -> None:
        try:
            await asyncio.to_thread(self._free)
        except Exception:
            # It frees itself after ROUND_LEASE_TIMEOUT.
            logger.exception("Could not release the round lease")

    def _free(self) -> None:
        # Under the guard: the lease as the last save or renewal left it.
        with self._guard:
            held_at, self._held_at = self._held_at, None
            if held_at is None:
                return
            with self._session_factory.begin() as session:
                StatusRepository(session).release(ROUND_LEASE, held_at=held_at)
