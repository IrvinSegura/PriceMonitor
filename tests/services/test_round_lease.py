"""The round lease on its own: which process checks prices right now."""

import asyncio
from datetime import timedelta

import pytest

from price_monitor.services import round_lease
from price_monitor.services.round_lease import ROUND_LEASE_TIMEOUT, LeaseLostError, RoundLease
from price_monitor.storage.models import utcnow
from price_monitor.storage.status import ROUND_LEASE, ROUND_PROGRESS, StatusRepository


def _held_by_another(session_factory) -> None:
    now = utcnow()
    with session_factory.begin() as session:
        assert StatusRepository(session).claim(ROUND_LEASE, now=now, free_before=now)


def _stored(session_factory, name: str = ROUND_LEASE):
    with session_factory() as session:
        return StatusRepository(session).get(name)


async def test_one_process_holds_it_until_it_lets_go(session_factory) -> None:
    first, second = RoundLease(session_factory), RoundLease(session_factory)

    assert await first.take(wait=False)
    assert first.held_at is not None and not first.lost
    assert not await second.take(wait=False)

    await first.release()
    assert first.held_at is None and _stored(session_factory) is None
    assert await second.take(wait=False)


async def test_waiting_gives_up_after_a_while(session_factory, monkeypatch) -> None:
    monkeypatch.setattr(round_lease, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(round_lease, "POLL_SECONDS", 0.01)
    _held_by_another(session_factory)

    assert not await RoundLease(session_factory).take(wait=True)


async def test_a_lease_left_by_a_stopped_process_expires(session_factory) -> None:
    long_ago = utcnow() - ROUND_LEASE_TIMEOUT - timedelta(minutes=1)
    with session_factory.begin() as session:
        StatusRepository(session).claim(ROUND_LEASE, now=long_ago, free_before=long_ago)

    assert await RoundLease(session_factory).take(wait=False)


async def test_renewing_moves_it_and_marks_progress_only_when_asked(session_factory) -> None:
    lease = RoundLease(session_factory)
    await lease.take(wait=False)
    taken_at = lease.held_at

    assert lease.renew()
    assert lease.held_at is not None and taken_at is not None and lease.held_at >= taken_at
    assert _stored(session_factory, ROUND_PROGRESS) is None
    assert lease.renew(mark_progress=True)
    assert _stored(session_factory, ROUND_PROGRESS) == lease.held_at


async def test_a_lease_taken_over_is_lost(session_factory) -> None:
    lease = RoundLease(session_factory)
    await lease.take(wait=False)
    with session_factory.begin() as session:  # another process took it after a stall
        StatusRepository(session).set(ROUND_LEASE, utcnow() + timedelta(seconds=1))

    assert not lease.renew()
    assert lease.lost and lease.held_at is None


async def test_a_transaction_renews_it_in_the_same_commit(session_factory) -> None:
    lease = RoundLease(session_factory)
    await lease.take(wait=False)

    with lease.transaction() as (session, now):
        StatusRepository(session).set(ROUND_PROGRESS, now)

    assert lease.held_at == now == _stored(session_factory)
    assert _stored(session_factory, ROUND_PROGRESS) == now


async def test_nothing_is_written_once_another_process_holds_it(session_factory) -> None:
    lease = RoundLease(session_factory)
    await lease.take(wait=False)
    with session_factory.begin() as session:
        StatusRepository(session).set(ROUND_LEASE, utcnow() + timedelta(seconds=1))

    with pytest.raises(LeaseLostError), lease.transaction() as (session, now):
        StatusRepository(session).set(ROUND_PROGRESS, now)

    assert lease.lost
    assert _stored(session_factory, ROUND_PROGRESS) is None
    with pytest.raises(LeaseLostError), lease.transaction():  # and from then on
        pass


async def test_a_failed_transaction_keeps_the_lease_as_it_was(session_factory) -> None:
    lease = RoundLease(session_factory)
    await lease.take(wait=False)
    held_at = lease.held_at

    with pytest.raises(RuntimeError), lease.transaction():
        raise RuntimeError("database is locked")

    assert lease.held_at == held_at == _stored(session_factory)


async def test_it_is_renewed_in_the_background_while_kept(session_factory, monkeypatch) -> None:
    monkeypatch.setattr(round_lease, "RENEW_SECONDS", 0.01)
    lease = RoundLease(session_factory)
    await lease.take(wait=False)
    taken_at = lease.held_at

    async with lease.kept(mark_progress=True):
        for _ in range(200):
            if lease.held_at != taken_at:
                break
            await asyncio.sleep(0.01)

    assert lease.held_at != taken_at
    assert _stored(session_factory, ROUND_PROGRESS) is not None
    await lease.release()
    assert _stored(session_factory) is None
