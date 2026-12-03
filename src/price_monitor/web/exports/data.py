"""The numbers behind the reports, gathered once for both the Excel and the PDF version."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from price_monitor.core.insights import InsightRules, PricePoint, PriceVerdict
from price_monitor.services.reports import AlertView, build_report
from price_monitor.storage.models import Subscription, User
from price_monitor.storage.repository import PriceSummary, ProductRepository
from price_monitor.storage.users import UserRepository
from price_monitor.web.views import host

# The reports show at most this many checks of price history: the newest ones. Read in SQL,
# so a long history never sits in memory whole, and well under a sheet's 1,048,576 rows.
MAX_HISTORY_POINTS = 50_000
# Products whose prices are read and held at once while a report is made.
_BATCH = 100


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    email: str | None
    provider: str | None
    telegram: bool
    is_admin: bool
    is_pending: bool
    is_blocked: bool
    created_at: datetime


@dataclass(frozen=True)
class ProductLine:
    """One product someone tracks: where its price stands and everything it has cost."""

    product_id: int
    name: str
    url: str
    store: str
    # The store's photo of the product, when its page had one.
    image_url: str | None
    is_active: bool
    target_price: Decimal | None
    target_reached: bool
    currency: str | None
    current_price: Decimal | None
    usual_price: Decimal | None
    # Negative: below its usual price.
    versus_usual: Decimal | None
    lowest_price: Decimal | None
    highest_price: Decimal | None
    verdict: PriceVerdict | None
    last_checked: datetime | None
    last_error: str | None
    tracked_since: datetime
    history: list[PricePoint]
    alerts: list[AlertView]
    # Every check stored, however much of the history is shown (see MAX_HISTORY_POINTS).
    checks: int = 0
    # Set when older checks of this product were left out of `history`: where it starts.
    # Anything worked out from the history (its price changes, its chart) only covers this.
    history_from: datetime | None = None


@dataclass(frozen=True)
class UserReport:
    generated_at: datetime
    person: Person
    products: list[ProductLine]

    @property
    def active(self) -> int:
        return sum(1 for line in self.products if line.is_active)

    @property
    def with_target(self) -> int:
        return sum(1 for line in self.products if line.target_price is not None)

    @property
    def targets_reached(self) -> int:
        return sum(1 for line in self.products if line.target_reached)

    @property
    def real_discounts(self) -> int:
        return sum(1 for line in self.products if line.verdict == PriceVerdict.REAL_DISCOUNT)

    @property
    def fake_discounts(self) -> int:
        return sum(1 for line in self.products if line.verdict == PriceVerdict.FAKE_DISCOUNT)

    @property
    def checks(self) -> int:
        return sum(line.checks for line in self.products)

    @property
    def history_from(self) -> datetime | None:
        return earliest_history_from(self.products)


@dataclass(frozen=True)
class SubscriptionLine:
    id: int
    user: str
    user_email: str | None
    product: ProductLine
    user_id: int = 0


@dataclass(frozen=True)
class SubscriptionsReport:
    generated_at: datetime
    lines: list[SubscriptionLine]

    @property
    def active(self) -> int:
        return sum(1 for line in self.lines if line.product.is_active)

    @property
    def users(self) -> int:
        return len({line.user_id for line in self.lines})  # two people may share a name

    @property
    def products(self) -> int:
        return len({line.product.product_id for line in self.lines})

    @property
    def targets_reached(self) -> int:
        return sum(1 for line in self.lines if line.product.target_reached)

    @property
    def history_from(self) -> datetime | None:
        return earliest_history_from(line.product for line in self.lines)


def earliest_history_from(products: Iterable[ProductLine]) -> datetime | None:
    """Where the history shown starts when the report left older checks out, else None."""
    return min((p.history_from for p in products if p.history_from is not None), default=None)


def user_report(
    sessions: sessionmaker[Session],
    user_id: int,
    *,
    now: datetime,
    rules: InsightRules,
    full: bool = True,
) -> UserReport:
    """Everything one person tracks. Without `full`, only where each price stands: no
    history or alerts, for a page that shows none. Raises UserNotFoundError."""
    with sessions() as session:
        user = UserRepository(session).get(user_id)
        repository = ProductRepository(session)
        subscriptions = repository.subscriptions_of(user.id)
        products = _lines(repository, subscriptions, now=now, rules=rules, full=full)
        return UserReport(now, _person(user), products)


def subscriptions_report(
    sessions: sessionmaker[Session], *, now: datetime, rules: InsightRules
) -> SubscriptionsReport:
    """Every subscription of every user, grouped by user, with each product's prices."""
    with sessions() as session:
        repository = ProductRepository(session)
        subscriptions = session.scalars(
            select(Subscription)
            .options(selectinload(Subscription.user), selectinload(Subscription.product))
            .join(Subscription.user)
            .order_by(User.name, Subscription.id)
        ).all()
        products = _lines(repository, subscriptions, now=now, rules=rules)
        lines = [
            SubscriptionLine(
                id=subscription.id,
                user=subscription.user.name,
                user_email=subscription.user.email,
                product=product,
                user_id=subscription.user_id,
            )
            for subscription, product in zip(subscriptions, products, strict=True)
        ]
        return SubscriptionsReport(now, lines)


def _lines(
    repository: ProductRepository,
    subscriptions: Sequence[Subscription],
    *,
    now: datetime,
    rules: InsightRules,
    full: bool = True,
) -> list[ProductLine]:
    """Each subscription's line, in their order. Prices are read _BATCH products at a time:
    the usual price needs each product's whole reference window, and only the part of it
    the report shows is kept once its lines are made."""
    product_ids = list(dict.fromkeys(s.product_id for s in subscriptions))
    window_start = now - timedelta(days=rules.reference_window_days)
    # One small row per product, read from an index: also says how many checks there are.
    summaries = repository.summaries(product_ids=product_ids) if product_ids else {}
    if full:
        checks = sum(summary.observation_count for summary in summaries.values())
        # Finding the cutoff sorts the newest checks; with fewer than the limit there is none.
        cutoff = (
            repository.nth_newest_check(product_ids, MAX_HISTORY_POINTS)
            if checks > MAX_HISTORY_POINTS
            else None
        )
        chart_since = datetime.min if cutoff is None else cutoff
        read_since = None if cutoff is None else min(cutoff, window_start)
    else:
        chart_since, read_since = now, window_start
    by_product: dict[int, list[Subscription]] = {}
    for subscription in subscriptions:
        by_product.setdefault(subscription.product_id, []).append(subscription)
    lines: dict[int, ProductLine] = {}
    for start in range(0, len(product_ids), _BATCH):
        batch = product_ids[start : start + _BATCH]
        prices = _Prices(
            {product_id: summaries[product_id] for product_id in batch if product_id in summaries},
            repository.price_points_for(batch, since=read_since),
            chart_since,
        )
        for product_id in batch:
            for subscription in by_product[product_id]:
                lines[subscription.id] = _line(
                    repository, subscription, prices, now=now, rules=rules, full=full
                )
    return [lines[subscription.id] for subscription in subscriptions]


@dataclass(frozen=True)
class _Prices:
    """A batch of the report's products, read in one go: a product ten people track is not
    read ten times, and no product costs a query of its own."""

    summaries: dict[int, PriceSummary]
    # Each product's prices since the earlier of `chart_since` and the usual price's window.
    points: dict[int, list[PricePoint]]
    # Where the history shown starts: the newest MAX_HISTORY_POINTS checks of the report.
    chart_since: datetime


def _person(user: User) -> Person:
    return Person(
        id=user.id,
        name=user.name,
        email=user.email,
        provider=user.oidc_provider,
        telegram=user.telegram_chat_id is not None,
        is_admin=user.is_admin,
        is_pending=user.is_pending,
        is_blocked=user.is_blocked,
        created_at=user.created_at,
    )


def _line(
    repository: ProductRepository,
    subscription: Subscription,
    prices: _Prices,
    *,
    now: datetime,
    rules: InsightRules,
    full: bool = True,
) -> ProductLine:
    # Without `full`, the chart starts now: only the usual price's window is read.
    report = build_report(
        repository,
        subscription,
        now=now,
        rules=rules,
        since=prices.chart_since,
        summaries=prices.summaries,
        window_points=prices.points.get(subscription.product_id, []),
        with_alerts=full,
    )
    assessment = report.assessment
    target = report.target_price
    current = report.current_price
    versus = None
    if assessment is not None and assessment.percent_below_reference is not None:
        versus = -assessment.percent_below_reference
    product = subscription.product
    summary = prices.summaries.get(product.id)
    return ProductLine(
        product_id=report.product_id,
        name=report.name,
        url=report.url,
        store=host(report.url),
        image_url=product.image_url,
        is_active=report.is_active,
        target_price=target,
        target_reached=target is not None and current is not None and current <= target,
        currency=report.currency,
        current_price=current,
        usual_price=assessment.reference_price if assessment else None,
        versus_usual=versus,
        lowest_price=report.lowest_price,
        highest_price=report.highest_price,
        verdict=assessment.verdict if assessment else None,
        last_checked=product.last_checked_at,
        last_error=report.last_error,
        tracked_since=subscription.created_at,
        history=report.points,
        alerts=report.alerts,
        checks=summary.observation_count if summary else 0,
        # Checks read from before the cut (the price at its start, or the usual price's
        # window) mean this product had some, and they were left out of the history.
        history_from=(
            prices.chart_since
            if full
            and any(
                point.observed_at < prices.chart_since
                for point in prices.points.get(product.id, [])
            )
            else None
        ),
    )
