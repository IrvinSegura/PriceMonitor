"""One round of price checks: scrape every product, store the prices, alert on real drops.

Each product is downloaded once per round however many users track it; then every active
subscription is evaluated against its own target and gets its own alert, in its own chat."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from price_monitor.config import Settings
from price_monitor.core.alerts import (
    AlertReason,
    PriceHistoryContext,
    evaluate_alerts,
    format_alert_message,
)
from price_monitor.core.insights import (
    InsightRules,
    PriceAssessment,
    PricePoint,
    PriceVerdict,
    assess_price,
    in_currency,
)
from price_monitor.core.money import format_money, from_cents, same_currency, to_cents
from price_monitor.i18n import use_language
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.extractors import PriceNotFoundError
from price_monitor.scraping.scraper import PageSource, ScrapeResult, scrape
from price_monitor.services import activity
from price_monitor.services.heartbeat import Ping, heartbeat_of
from price_monitor.services.notifications import NotificationError, Notifier, build_notifier
from price_monitor.services.round_lease import LeaseLostError, RoundLease
from price_monitor.storage.models import Product, Subscription, utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.status import ROUND_FINISHED, ROUND_STARTED, StatusRepository

logger = logging.getLogger(__name__)

# Alerts that failed to send are retried on later rounds, but not once they are this old.
UNDELIVERED_RETRY_WINDOW = timedelta(hours=24)
# A price far from the usual one is first taken for a misread. Seen for this long, it is a
# real new price (a pre-order that opens, a lasting hike) and comparisons start from it.
NEW_PRICE_CONFIRMATION = timedelta(hours=24)
# Readings within 10% of the price being confirmed count as that same price.
_SAME_NEW_PRICE = Decimal("0.1")
# Scheduled rounds space out the checks of a failing product: 1h, 2h, 4h... up to this.
MAX_FAILURE_BACKOFF = timedelta(hours=24)
# Rounds don't start to the second: an hourly product checked 59:58 later is still due.
_ROUND_SLACK = timedelta(minutes=5)
BUSY_ERROR = "Another check is running; try again in a few minutes"


@dataclass(frozen=True)
class _Target:
    id: int
    name: str
    url: str
    css_selector: str | None
    needs_browser: bool

    @classmethod
    def from_product(cls, product: Product) -> _Target:
        return cls(
            product.id, product.name, product.url, product.css_selector, product.needs_browser
        )


@dataclass(frozen=True)
class CheckResult:
    product_id: int
    product_name: str
    price: Decimal | None = None
    currency: str | None = None
    # Every reason any subscriber was alerted for; `alerts` has them per user ID.
    reasons: tuple[AlertReason, ...] = ()
    error: str | None = None
    verdict: PriceVerdict | None = None
    alerts: dict[int, tuple[AlertReason, ...]] = field(default_factory=dict)

    def reasons_for(self, user_id: int) -> tuple[AlertReason, ...]:
        return self.alerts.get(user_id, ())


@dataclass(frozen=True)
class _Delivery:
    alert_id: int
    chat_id: str | None
    message: str
    image: str | None = None


@dataclass(frozen=True)
class _Reading:
    """A price about to be stored, with what its alerts are judged against."""

    price: Decimal
    currency: str | None
    assessment: PriceAssessment
    previous_price: Decimal | None
    lowest_price: Decimal | None
    alerts_allowed: bool


@dataclass(frozen=True)
class _Notice:
    """A message about the product itself: it can't be read, or it can again. Unlike price
    alerts it is not stored to be resent; the product's next change of state says it anyway."""

    chat_id: str | None
    message: str
    image: str | None = None


@dataclass(frozen=True)
class _Saved:
    """What one product's check stored, and the messages to send for it now."""

    result: CheckResult
    deliveries: list[_Delivery] = field(default_factory=list)
    notices: list[_Notice] = field(default_factory=list)


class PriceChecker:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        source: PageSource,
        notifier: Notifier,
        *,
        rules: InsightRules,
        failure_alert_after: int = 3,
        pause_failing_after_days: int = 30,
        language: str = "en",
        heartbeat: Ping | None = None,
        needs_chat: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._source = source
        self._notifier = notifier
        self._rules = rules
        self._failure_alert_after = failure_alert_after
        self._pause_failing_after_days = pause_failing_after_days
        # PM_BOT_LANGUAGE: alerts and notices are written in it.
        self._language = language
        # The scheduled round and a /check from Telegram must not check the same product at
        # once: both would compare against the same previous price and alert twice.
        self._lock = asyncio.Lock()
        # PM_HEARTBEAT_URL: pinged after each full round, for an outside dead man's switch.
        self._heartbeat = heartbeat
        # With the Telegram bot, each user is told in their own chat, and someone who hasn't
        # connected one yet is told nothing: the notifier would send it to the owner's chat.
        # Their alerts wait, and are sent if they connect Telegram within the retry window.
        self._needs_chat = needs_chat
        # When the monitor last moved on (a round started or finished), for exiting a hung
        # one: monotonic, so a clock change can't fake it.
        self.last_progress = time.monotonic()
        # Another process (a manual `check`, a second `run`) may be checking prices too.
        self._lease = RoundLease(session_factory)

    @classmethod
    def from_settings(
        cls, settings: Settings, session_factory: sessionmaker[Session], source: PageSource
    ) -> PriceChecker:
        """The checker `run` and `check` use, with every PM_ setting that shapes it."""
        return cls(
            session_factory,
            source,
            build_notifier(settings),
            rules=settings.insight_rules(),
            failure_alert_after=settings.failure_alert_after,
            pause_failing_after_days=settings.pause_failing_after_days,
            language=settings.bot_language,
            heartbeat=heartbeat_of(settings),
            needs_chat=settings.telegram_enabled,
        )

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    async def check_all(self, *, user_id: int | None = None) -> list[CheckResult]:
        """Every product someone is checking, or with `user_id` only that user's active ones."""
        async with self._lock, _speaking(self._language):
            # A scheduled round skips its turn if another process is checking; someone who
            # asked for a check waits a little for it.
            if not await self._lease.take(wait=user_id is not None):
                logger.warning("Another process is checking prices; skipping this round")
                # Waiting on another process is not a hung monitor.
                self.last_progress = time.monotonic()
                return []
            try:
                # A scheduled round marks its progress for the dashboard's watchdog.
                async with self._lease.kept(mark_progress=user_id is None):
                    return await self._check_all(user_id)
            finally:
                await self._lease.release()

    async def _check_all(self, user_id: int | None) -> list[CheckResult]:
        if user_id is None:
            # For the watchdog: a round that never ends is a monitor that hung.
            await self._mark_safely(ROUND_STARTED)
        try:
            await self._resend_undelivered_alerts()
        except Exception:
            # The database may be busy for a moment; the alerts wait for the next round.
            logger.exception("Could not resend the undelivered alerts")
        # Every database read and write of the checker runs in a worker thread: the bot (in
        # `run`) and the downloads share this event loop, and SQLite may make a write wait.
        targets = await asyncio.to_thread(self._targets, user_id)
        results = await self._check(targets)
        if user_id is None:
            await self._mark_safely(ROUND_FINISHED)
            if self._heartbeat is not None:
                await self._heartbeat()
        return results

    def _targets(self, user_id: int | None) -> list[_Target]:
        with self._session_factory() as session:
            repository = ProductRepository(session)
            if user_id is None:
                now = utcnow()
                products = [
                    product
                    for product in repository.list_products(active_only=True)
                    if self._due(product, now)
                ]
            else:
                products = [
                    subscription.product
                    for subscription in repository.subscriptions_of(user_id)
                    if subscription.is_active
                ]
            return [_Target.from_product(product) for product in products]

    async def _mark_safely(self, name: str) -> None:
        self.last_progress = time.monotonic()
        try:
            await asyncio.to_thread(self._set_mark, name, utcnow())
        except Exception:
            # Only the watchdog reads it; a busy database must not cost the whole round.
            logger.exception("Could not mark %s", name)

    def _set_mark(self, name: str, at: datetime) -> None:
        with self._session_factory.begin() as session:
            StatusRepository(session).set(name, at)

    async def check_one(self, product_id: int, *, user_id: int | None = None) -> CheckResult:
        """Checks one product now, even if paused. With `user_id`, only one that user tracks.

        Raises ProductNotFoundError."""
        target = await asyncio.to_thread(self._target_of, product_id, user_id)
        async with self._lock, _speaking(self._language):
            if not await self._lease.take(wait=True):
                return CheckResult(target.id, target.name, error=BUSY_ERROR)
            try:
                async with self._lease.kept():
                    [result] = await self._check([target])
            finally:
                await self._lease.release()
        return result

    def _target_of(self, product_id: int, user_id: int | None) -> _Target:
        with self._session_factory() as session:
            repository = ProductRepository(session)
            product = (
                repository.get(product_id)
                if user_id is None
                else repository.get_subscription(user_id, product_id).product
            )
            return _Target.from_product(product)

    def _due(self, product: Product, now: datetime) -> bool:
        """A product that keeps failing waits longer and longer between scheduled checks, so a
        dead page is not downloaded every round for weeks. Checks someone asks for don't wait."""
        extra = product.consecutive_failures - self._failure_alert_after
        if extra < 0 or product.last_checked_at is None:
            return True
        wait = min(timedelta(hours=2 ** min(extra, 10)), MAX_FAILURE_BACKOFF)
        return now - product.last_checked_at >= wait - _ROUND_SLACK

    async def _resend_undelivered_alerts(self) -> None:
        expired, pending = await asyncio.to_thread(self._undelivered_alerts)
        if expired:
            logger.warning(
                "Gave up on %d alert(s) that could not be delivered in %s; "
                "they are listed as 'gave up' in the dashboard",
                expired,
                UNDELIVERED_RETRY_WINDOW,
            )
        for delivery in pending:
            # Checked against the database before each one: once another process holds the
            # lease, it resends these same alerts.
            if not await asyncio.to_thread(self._lease.renew):
                return
            await self._deliver(delivery)

    def _undelivered_alerts(self) -> tuple[int, list[_Delivery]]:
        """Gives up on the alerts past the retry window (how many) and lists the rest."""
        now = utcnow()
        with self._session_factory.begin() as session:
            expired = ProductRepository(session).give_up_on_alerts(
                created_before=now - UNDELIVERED_RETRY_WINDOW, at=now
            )
        with self._session_factory() as session:
            pending = [
                # Text only: when a photo times out, Telegram may still have shown it, and
                # sending the photo again each round would repeat the whole alert.
                _Delivery(alert.id, alert.user.telegram_chat_id, alert.message, None)
                for alert in ProductRepository(session).undelivered_alerts(
                    since=now - UNDELIVERED_RETRY_WINDOW
                )
            ]
        return expired, pending

    async def _check(self, targets: Sequence[_Target]) -> list[CheckResult]:
        # Downloads run concurrently (the fetcher limits per-host pace). Each product is saved
        # and alerted on as soon as its page is read, so a slow store holds up nobody else and
        # a round cut short still keeps what it read; DB writes stay one at a time.
        async def scraped(index: int, target: _Target) -> tuple[int, ScrapeResult | str]:
            return index, await self._scrape(target)

        results: dict[int, CheckResult] = {}
        for next_done in asyncio.as_completed(
            [scraped(index, target) for index, target in enumerate(targets)]
        ):
            index, outcome = await next_done
            target = targets[index]
            if self._lease.lost:
                results[index] = CheckResult(target.id, target.name, error=BUSY_ERROR)
                continue
            results[index] = await self._process_safely(target, outcome)
            # For the watchdog: a long round that keeps saving prices is not stuck.
            self.last_progress = time.monotonic()
        return [results[index] for index in range(len(targets))]

    async def _process_safely(self, target: _Target, scraped: ScrapeResult | str) -> CheckResult:
        """One product's unexpected failure is recorded on that product; the round goes on."""
        try:
            return await self._process(target, scraped)
        except LeaseLostError:
            return CheckResult(target.id, target.name, error=BUSY_ERROR)
        except Exception as exc:
            logger.exception("Unexpected error while saving the price of %r", target.name)
            error = f"Unexpected error: {type(exc).__name__}"
            try:
                notices = await asyncio.to_thread(self._record_unexpected, target.id, error)
            except Exception:
                logger.exception("Could not record the failure of %r", target.name)
                notices = []
            await self._tell(notices)
            return CheckResult(target.id, target.name, error=error)

    def _record_unexpected(self, product_id: int, error: str) -> list[_Notice]:
        with self._session_factory.begin() as session:
            repository = ProductRepository(session)
            product = repository.find(product_id)
            if product is None:
                return []
            return self._record_failure(repository, product, error, utcnow())

    async def _scrape(self, target: _Target) -> ScrapeResult | str:
        """The extracted price, or an error message: one bad page never stops the round."""
        try:
            return await scrape(
                self._source, target.url, target.css_selector, needs_browser=target.needs_browser
            )
        except (FetchError, PriceNotFoundError) as exc:
            return str(exc)
        except Exception as exc:
            logger.exception("Unexpected error while scraping %s", target.url)
            return f"Unexpected error: {type(exc).__name__}"

    async def _process(self, target: _Target, scraped: ScrapeResult | str) -> CheckResult:
        # Synchronous database work, off the event loop: the bot and the downloads go on.
        # The notices are sent only once it is saved: a rolled-back failure was never recorded.
        saved = await asyncio.to_thread(self._save, target, scraped)
        # "It can be read again" comes before the alerts about the price it was read at.
        await self._tell(saved.notices)
        for delivery in saved.deliveries:
            await self._deliver(delivery)
        return saved.result

    def _save(self, target: _Target, scraped: ScrapeResult | str) -> _Saved:
        """Stores what one product's check found and the alerts it causes, and says which
        alerts and notices to send now."""
        # Renewed in the same commit: if the lease lapsed and another process took it,
        # nothing is saved, so no price or alert is stored twice.
        with self._lease.transaction() as (session, now):
            return self._save_in(session, target, scraped, now)

    def _save_in(
        self, session: Session, target: _Target, scraped: ScrapeResult | str, now: datetime
    ) -> _Saved:
        repository = ProductRepository(session)
        product = repository.find(target.id)
        if product is None:
            return _Saved(CheckResult(target.id, target.name, error="Product was removed"))
        if isinstance(scraped, str):
            logger.warning("Could not check %r: %s", product.name, scraped)
            return _Saved(
                CheckResult(product.id, product.name, error=scraped),
                notices=self._record_failure(repository, product, scraped, now),
            )
        return self._save_price(session, repository, product, scraped, now)

    def _save_price(
        self,
        session: Session,
        repository: ProductRepository,
        product: Product,
        scraped: ScrapeResult,
        now: datetime,
    ) -> _Saved:
        outcome = scraped.extracted
        _note_how_it_was_read(product, scraped)
        history = in_currency(self._comparable_history(repository, product, now), outcome.currency)
        assessment = assess_price(outcome.price, history, today=now.date(), rules=self._rules)
        accepted = False
        if assessment.verdict is PriceVerdict.SUSPICIOUS:
            if not _held_for_a_day(product, outcome.price, outcome.currency, now):
                # Far more likely a selector that grabbed the wrong number than a real 80%
                # sale or a 4x price; storing it would also poison every later comparison.
                error = _suspicious_error(outcome.price, outcome.currency, assessment)
                logger.warning("Suspicious price for %r: %s", product.name, error)
                return _Saved(
                    CheckResult(product.id, product.name, error=error, verdict=assessment.verdict),
                    notices=self._record_failure(repository, product, error, now),
                )
            # The same far-off price for a day is no misread: it is the price now, and the
            # old prices no longer say what is usual for it.
            accepted = True
            product.baseline_since = now
            logger.warning(
                "%r kept a price far from its usual one for a day; it is its price now",
                product.name,
            )
        product.suspect_price_cents = None
        product.suspect_currency = None
        product.suspect_since = None

        previous = repository.latest_observation(product.id)
        switched = previous is not None and not same_currency(previous.currency, outcome.currency)
        if previous is not None and switched:
            logger.warning(
                "%r changed currency from %s to %s; its comparisons start over",
                product.name,
                previous.currency,
                outcome.currency,
            )
        reading = _Reading(
            outcome.price,
            outcome.currency,
            assessment,
            previous_price=None if previous is None or switched else previous.price,
            lowest_price=repository.lowest_price(
                product.id, currency=outcome.currency, since=product.baseline_since
            ),
            # The target is a number in the old currency: no alert can be trusted on a switch.
            # Nor on the reading that settles a new price: its subscribers get a notice
            # instead, and the target is checked against it from the next round.
            alerts_allowed=not (switched or accepted),
        )
        # Its subscribers were told it couldn't be read; now they hear it is back.
        was_failing = product.consecutive_failures >= self._failure_alert_after
        repository.record_observation(
            product,
            price=outcome.price,
            currency=outcome.currency,
            source=outcome.source,
            observed_at=now,
        )
        alerts, deliveries = self._alert_subscribers(session, repository, product, reading, now)
        message: str | None = None
        if accepted:
            message = activity.new_usual_price(
                name=product.name,
                url=product.url,
                price=outcome.price,
                currency=outcome.currency,
                usual=assessment.reference_price,
            )
        elif was_failing:
            message = activity.readable_again(
                name=product.name, url=product.url, price=outcome.price, currency=outcome.currency
            )
        result = CheckResult(
            product.id,
            product.name,
            outcome.price,
            outcome.currency,
            tuple(dict.fromkeys(r for reasons in alerts.values() for r in reasons)),
            verdict=assessment.verdict,
            alerts=alerts,
        )
        notices = [] if message is None else self._notices_for(repository, product, message)
        return _Saved(result, deliveries, notices)

    def _alert_subscribers(
        self,
        session: Session,
        repository: ProductRepository,
        product: Product,
        reading: _Reading,
        now: datetime,
    ) -> tuple[dict[int, tuple[AlertReason, ...]], list[_Delivery]]:
        """Stores the alerts each active subscriber gets for this reading."""
        alerts: dict[int, tuple[AlertReason, ...]] = {}
        deliveries: list[_Delivery] = []
        if not reading.alerts_allowed:
            return alerts, deliveries
        for subscription in repository.active_subscriptions(product.id):
            context = PriceHistoryContext(
                previous_price=reading.previous_price,
                lowest_price=reading.lowest_price,
                target_price=subscription.target_price,
                target_notified=subscription.target_notified,
            )
            reasons = evaluate_alerts(
                reading.price,
                context,
                drop_threshold_percent=self._rules.discount_percent,
                assessment=reading.assessment,
            )
            if subscription.target_price is not None:
                # Marked even if delivery fails: the alert is stored and resent from there.
                # Only while the target is the one just evaluated: someone may have set a
                # new one meanwhile, and that one must still get its alert.
                session.execute(
                    update(Subscription)
                    .where(
                        Subscription.id == subscription.id,
                        Subscription.target_price_cents == subscription.target_price_cents,
                    )
                    .values(target_notified=reading.price <= subscription.target_price)
                    .execution_options(synchronize_session=False)
                )
            if not reasons:
                continue
            message = format_alert_message(
                product_name=product.name,
                url=product.url,
                new_price=reading.price,
                currency=reading.currency,
                context=context,
                reasons=reasons,
                assessment=reading.assessment,
            )
            # Stored before sending: a Telegram outage only delays the alert, never loses it.
            alert = repository.record_alert(
                product,
                user_id=subscription.user_id,
                reasons=reasons,
                price=reading.price,
                message=message,
                created_at=now,
            )
            alerts[subscription.user_id] = tuple(reasons)
            deliveries.append(
                _Delivery(alert.id, subscription.user.telegram_chat_id, message, product.image_url)
            )
        return alerts, deliveries

    def _record_failure(
        self, repository: ProductRepository, product: Product, error: str, at: datetime
    ) -> list[_Notice]:
        """Records the failure; on the one that makes it `failure_alert_after` in a row, the
        people tracking it are told, once for the whole streak."""
        repository.record_failure(product, error, at)
        notices: list[_Notice] = []
        if product.consecutive_failures == self._failure_alert_after:
            message = activity.cannot_read(
                name=product.name,
                url=product.url,
                error=error,
                checks=product.consecutive_failures,
            )
            notices += self._notices_for(repository, product, message)
        failing_for = at - (product.failing_since or at)
        if failing_for >= timedelta(days=self._pause_failing_after_days):
            notices += self._pause_broken(repository, product, at)
        return notices

    def _pause_broken(
        self, repository: ProductRepository, product: Product, at: datetime
    ) -> list[_Notice]:
        """Pauses a product that could not be read for weeks, for everyone still checking it."""
        message = activity.paused_while_failing(
            name=product.name, url=product.url, days=self._pause_failing_after_days
        )
        notices = self._notices_for(repository, product, message)
        # Someone who resumes it gets the full time again before the next pause. Nothing is
        # paused if someone just resumed it: that restarted its clock already.
        if product.failing_since is None or not repository.pause_failing(
            product, failing_since=product.failing_since, at=at
        ):
            return []
        logger.warning(
            "Paused %r: its price could not be read for %d days",
            product.name,
            self._pause_failing_after_days,
        )
        return notices

    def _comparable_history(
        self, repository: ProductRepository, product: Product, now: datetime
    ) -> list[PricePoint]:
        return repository.usual_price_points(
            product, now=now, window_days=self._rules.reference_window_days
        )

    @staticmethod
    def _notices_for(
        repository: ProductRepository, product: Product, message: str
    ) -> list[_Notice]:
        # Paused subscriptions get no alerts, so no news about the page either.
        return [
            _Notice(subscription.user.telegram_chat_id, message, product.image_url)
            for subscription in repository.active_subscriptions(product.id)
        ]

    def _reachable(self, chat_id: str | None) -> bool:
        return chat_id is not None or not self._needs_chat

    async def _tell(self, notices: Sequence[_Notice]) -> None:
        for notice in notices:
            if not self._reachable(notice.chat_id):
                continue
            try:
                await self._notifier.send(
                    notice.message, chat_id=notice.chat_id, image=notice.image
                )
            except NotificationError as exc:
                logger.warning("Could not tell a subscriber about the product: %s", exc)

    async def _deliver(self, delivery: _Delivery) -> None:
        if not self._reachable(delivery.chat_id):
            return  # left undelivered: see _needs_chat
        try:
            await self._notifier.send(
                delivery.message, chat_id=delivery.chat_id, image=delivery.image
            )
        except NotificationError as exc:
            logger.warning("Alert not delivered, will retry next round: %s", exc)
            return
        try:
            await asyncio.to_thread(self._mark_delivered, delivery.alert_id)
        except Exception:
            # The product was read fine; the alert stays unmarked and is sent once more.
            logger.exception("Alert #%d was sent but could not be marked so", delivery.alert_id)

    def _mark_delivered(self, alert_id: int) -> None:
        with self._session_factory.begin() as session:
            ProductRepository(session).mark_alert_delivered(alert_id, utcnow())


@contextlib.asynccontextmanager
async def _speaking(language: str) -> AsyncIterator[None]:
    with use_language(language):
        yield


def _note_how_it_was_read(product: Product, scraped: ScrapeResult) -> None:
    if scraped.rendered and not product.needs_browser:
        # Next rounds skip the download that is known to lack the price.
        product.needs_browser = True
        logger.info("%r needs a browser to read its price; using it from now on", product.name)
    image = scraped.extracted.image
    if image and image != product.image_url:
        product.image_url = image  # stores change their photos over time


def _held_for_a_day(product: Product, price: Decimal, currency: str | None, now: datetime) -> bool:
    """Whether this far-off price is the one first seen at `suspect_since`, a day ago or
    more. If it is not that price, it becomes the one to watch from now."""
    since = product.suspect_since
    suspect = (
        None if product.suspect_price_cents is None else from_cents(product.suspect_price_cents)
    )
    if (
        since is None
        or suspect is None
        or not same_currency(product.suspect_currency, currency)
        or abs(price - suspect) > suspect * _SAME_NEW_PRICE
    ):
        product.suspect_price_cents = to_cents(price)
        product.suspect_currency = currency
        product.suspect_since = now
        return False
    return now - since >= NEW_PRICE_CONFIRMATION


def _suspicious_error(price: Decimal, currency: str | None, assessment: PriceAssessment) -> str:
    percent = assessment.percent_below_reference or Decimal(0)
    direction = f"{percent}% below" if percent >= 0 else f"{-percent}% above"
    usual = format_money(assessment.reference_price or price, currency)
    return (
        f"Ignored {format_money(price, currency)}: {direction} its usual {usual}, "
        "probably a scraping error"
    )
