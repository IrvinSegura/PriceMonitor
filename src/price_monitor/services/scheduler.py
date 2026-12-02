"""Long-running mode: checks every active product on a fixed interval until stopped, and
answers Telegram commands meanwhile when Telegram is configured."""

import asyncio
import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.orm import Session, sessionmaker

from price_monitor.config import Settings
from price_monitor.scraping.fetcher import PageFetcher
from price_monitor.services.accounts import ensure_owner
from price_monitor.services.checker import PriceChecker
from price_monitor.services.maintenance import run_maintenance_if_due
from price_monitor.services.watchdog import stale_after
from price_monitor.storage.database import create_session_factory
from price_monitor.telegram.api import TelegramApi
from price_monitor.telegram.bot import BotCommands, BotPolicy, TelegramBot

logger = logging.getLogger(__name__)


async def run_forever(settings: Settings) -> None:
    session_factory = create_session_factory(
        settings.database_url, auto_migrate=settings.auto_migrate
    )
    # Links the products of earlier single-user versions to PM_TELEGRAM_CHAT_ID.
    owner = ensure_owner(session_factory, settings.telegram_chat_id)
    logger.debug("Owner is user #%d", owner.id)
    async with PageFetcher.from_settings(settings) as fetcher:
        checker = PriceChecker.from_settings(settings, session_factory, fetcher)
        stop_watching = threading.Event()
        if settings.exit_when_stuck:
            # A thread, not a task: a hung event loop would never run a task.
            threading.Thread(
                target=_exit_when_stuck,
                args=(checker, stale_after(settings.check_interval_minutes), stop_watching),
                name="exit-when-stuck",
                daemon=True,
            ).start()
        scheduler = AsyncIOScheduler(event_loop=asyncio.get_running_loop())
        scheduler.add_job(
            _run_round,
            "interval",
            args=[checker],
            minutes=settings.check_interval_minutes,
            next_run_time=datetime.now(),
            # A slow round never overlaps the next one, and missed rounds collapse into one.
            max_instances=1,
            coalesce=True,
            id="check-prices",
        )
        scheduler.add_job(
            _maintain,
            "interval",
            args=[session_factory, settings],
            # An hourly look; the maintenance itself runs once a day.
            hours=1,
            # After the first round, which matters more right after a start.
            next_run_time=datetime.now() + timedelta(minutes=10),
            max_instances=1,
            coalesce=True,
            id="maintenance",
        )
        scheduler.start()
        logger.info("Checking prices every %d minutes", settings.check_interval_minutes)

        bot_api: TelegramApi | None = None
        bot_task: asyncio.Task | None = None
        if settings.telegram_enabled and settings.telegram_commands:
            bot_api = TelegramApi(settings.telegram_bot_token or "")
            policy = BotPolicy(
                registration=settings.registration,
                max_products_per_user=settings.max_products_per_user,
                adds_per_minute=settings.adds_per_minute,
                dashboard_url=settings.dashboard_url,
                language=settings.bot_language,
            )
            commands = BotCommands(
                session_factory, fetcher, checker, settings.insight_rules(), policy
            )
            bot = TelegramBot(bot_api, commands)
            bot_task = asyncio.create_task(bot.run(), name="telegram-bot")
            logger.info("Answering Telegram commands; send /help to the bot")
        try:
            await asyncio.Event().wait()
        finally:
            stop_watching.set()
            scheduler.shutdown(wait=False)
            if bot_task is not None:
                bot_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await bot_task
            if bot_api is not None:
                await bot_api.aclose()


# EX_SOFTWARE: the process gave up on itself; the restart policy starts a new one.
STUCK_EXIT_CODE = 70


def _exit_when_stuck(
    checker: PriceChecker,
    limit: timedelta,
    stop: threading.Event,
    *,
    every: float = 60.0,
    clock: Callable[[], float] = time.monotonic,
    exit: Callable[[int], object] = os._exit,
) -> None:
    """Ends the process when no round started or finished within `limit`: a round that hung,
    or an event loop that stopped running. Between rounds the monitor waits less than that."""
    while not stop.wait(every):
        stuck_for = clock() - checker.last_progress
        if stuck_for > limit.total_seconds():
            logger.critical(
                "No round of checks started or finished in %d minutes: exiting so the "
                "monitor is restarted",
                stuck_for // 60,
            )
            for handler in logging.getLogger().handlers:
                handler.flush()
            # os._exit: a normal exit would wait for the hung work forever.
            exit(STUCK_EXIT_CODE)
            return


async def _run_round(checker: PriceChecker) -> None:
    # Any failure is logged and the scheduler keeps going; the next round may succeed.
    try:
        results = await checker.check_all()
    except Exception:
        logger.exception("Price check round failed")
        return
    failed = sum(1 for result in results if result.error)
    alerts = sum(1 for result in results if result.reasons)
    logger.info("Checked %d products: %d alerts, %d failures", len(results), alerts, failed)


async def _maintain(session_factory: sessionmaker[Session], settings: Settings) -> None:
    try:
        # Compacting a large history and the backup take a while: off the event loop.
        await asyncio.to_thread(run_maintenance_if_due, session_factory, settings)
    except Exception:
        logger.exception("Database maintenance failed; it is tried again tomorrow")
