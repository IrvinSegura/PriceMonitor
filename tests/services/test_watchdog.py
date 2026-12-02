import asyncio
from datetime import timedelta

import pytest

from fakes import product_page, track
from price_monitor.config import Settings
from price_monitor.core.insights import InsightRules
from price_monitor.services.checker import PriceChecker
from price_monitor.services.watchdog import check_monitor, monitor_health, watch_monitor
from price_monitor.storage.models import utcnow
from price_monitor.storage.status import (
    MONITOR_WARNING,
    ROUND_FINISHED,
    ROUND_PROGRESS,
    ROUND_STARTED,
    StatusRepository,
)
from price_monitor.storage.users import UserRepository

URL = "https://store.example/p/1"
HOURLY = Settings(check_interval_minutes=60, backup_dir="", bot_language="en")


class Sent:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def __call__(self, chat_id: str, text: str) -> None:
        self.messages.append((chat_id, text))


def mark(session_factory, name: str, ago: timedelta) -> None:
    with session_factory.begin() as session:
        StatusRepository(session).set(name, utcnow() - ago)


@pytest.fixture
def admins(session_factory) -> None:
    with session_factory.begin() as session:
        users = UserRepository(session)
        users.add(name="Owner", chat_id="100", is_admin=True)
        users.add(name="Ana", chat_id="200")  # not an admin: not told


async def test_scheduled_rounds_leave_their_marks_and_manual_checks_dont(
    session_factory, source, notifier
) -> None:
    with session_factory.begin() as session:
        track(session, url=URL)
    source.pages[URL] = product_page("100")
    checker = PriceChecker(session_factory, source, notifier, rules=InsightRules())

    await checker.check_all(user_id=1)
    assert monitor_health(session_factory, HOURLY, now=utcnow()).last_round is None

    await checker.check_all()
    with session_factory() as session:
        status = StatusRepository(session)
        assert status.get(ROUND_STARTED) <= status.get(ROUND_FINISHED)


def test_the_monitor_is_stale_after_two_missed_rounds(session_factory) -> None:
    now = utcnow()
    assert monitor_health(session_factory, HOURLY, now=now).stale is False  # never ran

    mark(session_factory, ROUND_FINISHED, timedelta(minutes=119))
    assert monitor_health(session_factory, HOURLY, now=utcnow()).stale is False
    mark(session_factory, ROUND_FINISHED, timedelta(minutes=121))
    assert monitor_health(session_factory, HOURLY, now=utcnow()).stale is True

    # A long round that started hours ago but keeps saving prices: not stuck.
    mark(session_factory, ROUND_STARTED, timedelta(minutes=150))
    mark(session_factory, ROUND_PROGRESS, timedelta(minutes=1))
    assert monitor_health(session_factory, HOURLY, now=utcnow()).stale is False

    # A round that started a moment ago and is still going: not stuck yet.
    mark(session_factory, ROUND_PROGRESS, timedelta(minutes=200))
    mark(session_factory, ROUND_STARTED, timedelta(minutes=5))
    assert monitor_health(session_factory, HOURLY, now=utcnow()).stale is False


async def test_admins_are_told_once_when_it_stops_and_when_it_is_back(
    session_factory, admins
) -> None:
    send = Sent()
    mark(session_factory, ROUND_FINISHED, timedelta(hours=3))

    for _ in range(3):
        await check_monitor(session_factory, HOURLY, send, now=utcnow())

    [(chat, text)] = send.messages
    assert chat == "100"
    assert text.splitlines()[0] == "⚠️ <b>The price monitor stopped</b>"

    mark(session_factory, ROUND_FINISHED, timedelta(minutes=1))
    await check_monitor(session_factory, HOURLY, send, now=utcnow())
    await check_monitor(session_factory, HOURLY, send, now=utcnow())

    assert len(send.messages) == 2
    assert send.messages[1][1].splitlines()[0] == "✅ <b>The price monitor is running again</b>"
    with session_factory() as session:
        assert StatusRepository(session).get(MONITOR_WARNING) is None


async def test_the_warning_is_in_the_bots_language(session_factory, admins) -> None:
    send = Sent()
    mark(session_factory, ROUND_FINISHED, timedelta(hours=3))

    spanish = Settings(check_interval_minutes=60, backup_dir="", bot_language="es")
    await check_monitor(session_factory, spanish, send, now=utcnow())

    assert send.messages[0][1].splitlines()[0] == "⚠️ <b>El monitor de precios se detuvo</b>"


async def test_the_watch_goes_on_after_an_error(session_factory, admins) -> None:
    mark(session_factory, ROUND_FINISHED, timedelta(hours=3))
    attempts = []

    async def flaky(chat_id: str, text: str) -> None:
        attempts.append(chat_id)
        raise RuntimeError("Telegram is down")

    sleeps = 0

    async def sleep(_seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps > 2:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await watch_monitor(session_factory, HOURLY, flaky, sleep=sleep)

    assert attempts == ["100"]  # tried once, then the warning counted as given
