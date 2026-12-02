"""Read models for the dashboard and CLI: one product's prices, insights and alerts."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from price_monitor.core.insights import (
    InsightRules,
    PriceAssessment,
    PricePoint,
    assess_price,
    in_currency,
)
from price_monitor.core.money import from_cents
from price_monitor.storage.models import Subscription
from price_monitor.storage.repository import PriceSummary, ProductRepository

_RECENT_ALERTS = 20


@dataclass(frozen=True)
class AlertView:
    created_at: datetime
    reasons: tuple[str, ...]
    price: Decimal
    delivered: bool
    gave_up: bool = False


@dataclass(frozen=True)
class ProductReport:
    product_id: int
    name: str
    url: str
    is_active: bool
    needs_browser: bool
    last_error: str | None
    target_price: Decimal | None
    currency: str | None
    current_price: Decimal | None
    lowest_price: Decimal | None
    highest_price: Decimal | None
    assessment: PriceAssessment | None
    points: list[PricePoint]
    alerts: list[AlertView]


def build_report(
    repository: ProductRepository,
    subscription: Subscription,
    *,
    now: datetime,
    rules: InsightRules,
    since: datetime | None = None,
    summaries: dict[int, PriceSummary] | None = None,
    window_points: list[PricePoint] | None = None,
    with_alerts: bool = True,
) -> ProductReport:
    """One user's view of a product: shared prices, their own target, pause and alerts.

    `since` limits the chart points; the usual price always uses the full reference window.
    For many products at once, pass `summaries` and `window_points` (the product's prices
    since whichever comes first, `since` or the start of the reference window, from
    `price_points_for`), each read in one go for all of them, and leave the alerts out where
    they are not shown."""
    product = subscription.product
    if summaries is None:
        summaries = repository.summaries(product_ids=[product.id])
    summary = summaries.get(product.id)
    current = summary.last_price if summary else None
    currency = summary.last_currency if summary else None
    window_start = now - timedelta(days=rules.reference_window_days)
    if since is not None and window_points is not None:
        # Both are cut from the points already read, whichever period is longer.
        chart = _from(window_points, since)
        usual = _usual(_from(window_points, window_start), product.baseline_since, window_start)
    elif since is not None and since >= window_start:
        # One read serves both: the chart's period lies inside the usual price's window.
        recent = repository.price_points(product.id, since=window_start)
        chart = _from(recent, since)
        usual = _usual(recent, product.baseline_since, window_start)
    else:
        chart = repository.price_points(product.id, since=since)
        usual = None
    # Only prices in the current currency: one chart axis, one usual price.
    points = in_currency(chart, currency)

    assessment = None
    if current is not None:
        # The same prices the checker judges by, so the page and the alerts agree.
        window = in_currency(
            usual
            if usual is not None
            else repository.usual_price_points(
                product, now=now, window_days=rules.reference_window_days
            ),
            currency,
        )
        assessment = assess_price(current, window, today=now.date(), rules=rules)

    return ProductReport(
        product_id=product.id,
        name=product.name,
        url=product.url,
        is_active=subscription.is_active,
        needs_browser=product.needs_browser,
        last_error=product.last_error,
        target_price=subscription.target_price,
        currency=currency,
        current_price=current,
        lowest_price=summary.lowest_price if summary else None,
        highest_price=summary.highest_price if summary else None,
        assessment=assessment,
        points=points,
        alerts=[
            AlertView(
                created_at=alert.created_at,
                reasons=tuple(alert.reasons.split(",")),
                price=from_cents(alert.price_cents),
                delivered=alert.delivered_at is not None,
                gave_up=alert.gave_up_at is not None,
            )
            for alert in (
                repository.recent_alerts(
                    product.id, user_id=subscription.user_id, limit=_RECENT_ALERTS
                )
                if with_alerts
                else []
            )
        ],
    )


def _from(points: list[PricePoint], since: datetime) -> list[PricePoint]:
    """The points from `since` on, led by the last one before it (the price at the start),
    as ProductRepository.price_points gives them."""
    start = next((i for i, point in enumerate(points) if point.observed_at >= since), len(points))
    return points[max(start - 1, 0) :]


def _usual(
    points: list[PricePoint], baseline: datetime | None, window_start: datetime
) -> list[PricePoint]:
    """What ProductRepository.usual_price_points would read, from points already read."""
    if baseline is None or baseline <= window_start:
        return points
    return [point for point in points if point.observed_at >= baseline]


def price_changes(points: Sequence[PricePoint]) -> list[PricePoint]:
    """Keeps only the points where the price changed; hourly checks repeat the same price a lot."""
    changes: list[PricePoint] = []
    for point in points:
        if not changes or changes[-1].price != point.price:
            changes.append(point)
    return changes
