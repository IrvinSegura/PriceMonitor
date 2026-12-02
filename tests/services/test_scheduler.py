import asyncio
import logging
import threading
from datetime import timedelta
from types import SimpleNamespace

import httpx

from price_monitor.config import Settings
from price_monitor.core.insights import InsightRules
from price_monitor.services import scheduler
from price_monitor.services.checker import PriceChecker
from price_monitor.telegram.api import TelegramApi

TOKEN = "123456:SECRET-TOKEN"


class _ExplodingChecker:
    async def check_all(self):
        raise RuntimeError("database is gone")


async def test_a_failed_round_is_logged_and_the_scheduler_goes_on(caplog) -> None:
    with caplog.at_level(logging.ERROR):
        await scheduler._run_round(_ExplodingChecker())  # must not raise

    assert "Price check round failed" in caplog.text


async def test_runs_rounds_and_the_bot_until_cancelled(tmp_path, monkeypatch) -> None:
    rounds = asyncio.Event()
    run_round = scheduler._run_round

    async def counting_round(checker) -> None:
        await run_round(checker)
        rounds.set()

    calls: list[str] = []
    polled = asyncio.Event()

    class SlowTelegram(httpx.AsyncBaseTransport):
        """Long polling waits for messages; an instant answer would never yield the loop."""

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path.rsplit("/", 1)[-1])
            if calls[-1] == "getUpdates":
                polled.set()
            await asyncio.sleep(0.05)
            result = [] if calls[-1] == "getUpdates" else True
            return httpx.Response(200, json={"ok": True, "result": result})

    monkeypatch.setattr(scheduler, "_run_round", counting_round)
    monkeypatch.setattr(
        scheduler, "TelegramApi", lambda token: TelegramApi(token, transport=SlowTelegram())
    )
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'run.db'}",
        telegram_bot_token=TOKEN,
        telegram_chat_id="42",
        browser_fallback=False,
    )

    task = asyncio.create_task(scheduler.run_forever(settings))
    await asyncio.wait_for(rounds.wait(), timeout=10)  # the first round runs right away
    await asyncio.wait_for(polled.wait(), timeout=10)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert task.cancelled()
    # The bot introduced itself, against the fake API only.
    assert calls[:2] == ["getMe", "setMyCommands"]


async def test_the_hourly_look_runs_the_daily_maintenance(session_factory, tmp_path) -> None:
    from price_monitor.storage.status import BACKUP, MAINTENANCE, StatusRepository

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}", backup_dir=str(tmp_path / "copies")
    )

    await scheduler._maintain(session_factory, settings)

    with session_factory() as session:
        status = StatusRepository(session)
        assert status.get(MAINTENANCE) is not None and status.get(BACKUP) is not None
    assert len(list((tmp_path / "copies").iterdir())) == 1


async def test_a_failed_maintenance_is_logged_and_the_scheduler_goes_on(caplog) -> None:
    class Broken:
        def begin(self):
            raise RuntimeError("database is gone")

    with caplog.at_level(logging.ERROR):
        await scheduler._maintain(Broken(), Settings())  # must not raise

    assert "Database maintenance failed" in caplog.text


# Exiting a hung monitor, for the restart policy to start a new one


def test_a_monitor_with_no_progress_past_the_limit_exits() -> None:
    checker = SimpleNamespace(last_progress=0.0)
    codes: list[int] = []
    looks = iter([3600.0, 7300.0])  # within two hours, then past them

    scheduler._exit_when_stuck(
        checker,
        timedelta(hours=2),
        threading.Event(),
        every=0,
        clock=lambda: next(looks),
        exit=codes.append,
    )

    assert codes == [scheduler.STUCK_EXIT_CODE]


def test_a_monitor_waiting_between_rounds_keeps_running() -> None:
    checker = SimpleNamespace(last_progress=0.0)
    codes: list[int] = []
    stop = threading.Event()

    def clock() -> float:
        stop.set()  # one look, then the monitor shuts down normally
        return 3500.0

    scheduler._exit_when_stuck(
        checker, timedelta(hours=2), stop, every=0, clock=clock, exit=codes.append
    )

    assert codes == []


async def test_each_round_moves_the_progress_mark(session_factory, source, notifier) -> None:
    checker = PriceChecker(session_factory, source, notifier, rules=InsightRules())
    before = checker.last_progress
    await checker.check_all()
    assert checker.last_progress > before
