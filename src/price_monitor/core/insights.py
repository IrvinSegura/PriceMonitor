"""Reads a product's price history to tell real discounts from fake ones.

A store can raise a price for a few days and then "discount" it back to where it always was.
To catch that, every new price is compared with the product's usual price: the median of its
daily prices over a long window. The median ignores short spikes, so a brief price hike does
not move it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from statistics import median

from price_monitor.core.money import same_currency

_CENT = Decimal("0.01")
_TENTH = Decimal("0.1")


class PriceVerdict(StrEnum):
    INSUFFICIENT_HISTORY = "insufficient_history"
    NORMAL = "normal"
    REAL_DISCOUNT = "real_discount"
    FAKE_DISCOUNT = "fake_discount"
    SUSPICIOUS = "suspicious"


@dataclass(frozen=True)
class PricePoint:
    observed_at: datetime
    price: Decimal
    currency: str | None = None


@dataclass(frozen=True)
class InsightRules:
    # The reference window must be much longer than a typical price hike, or the hike
    # becomes the "usual" price and the fake discount looks real.
    reference_window_days: int = 60
    min_history_days: int = 7
    inflation_lookback_days: int = 14
    inflation_percent: Decimal = Decimal("10")
    discount_percent: Decimal = Decimal("5")
    suspicious_drop_percent: Decimal = Decimal("80")
    # 300% above = four times the usual price: a selector reading the wrong number, again.
    suspicious_rise_percent: Decimal = Decimal("300")


@dataclass(frozen=True)
class PriceAssessment:
    verdict: PriceVerdict
    reference_price: Decimal | None = None
    # Positive means the price is below its usual value.
    percent_below_reference: Decimal | None = None
    recent_peak: Decimal | None = None
    recent_peak_on: date | None = None


def in_currency(points: Sequence[PricePoint], currency: str | None) -> list[PricePoint]:
    """The points comparable with a price in `currency`; a store that switches currency
    starts a new history instead of looking like a huge drop or rise."""
    return [point for point in points if same_currency(point.currency, currency)]


def daily_prices(
    points: Sequence[PricePoint], *, start: date, end: date
) -> list[tuple[date, Decimal]]:
    """Closing price of each day in [start, end], carried forward over days without checks.

    Days before the first known price are left out. A price recorded before `start` seeds
    the first days, since that is what the product cost until the next check.
    """
    closing: dict[date, Decimal] = {}
    for point in sorted(points, key=lambda p: p.observed_at):
        closing[point.observed_at.date()] = point.price

    current: Decimal | None = None
    for day in sorted(closing):
        if day >= start:
            break
        current = closing[day]

    result: list[tuple[date, Decimal]] = []
    day = start
    while day <= end:
        current = closing.get(day, current)
        if current is not None:
            result.append((day, current))
        day += timedelta(days=1)
    return result


def assess_price(
    new_price: Decimal, history: Sequence[PricePoint], *, today: date, rules: InsightRules
) -> PriceAssessment:
    """Compares a price with the product's usual price.

    Today's own checks are not part of the baseline."""
    yesterday = today - timedelta(days=1)
    days = daily_prices(
        history, start=today - timedelta(days=rules.reference_window_days), end=yesterday
    )
    if len(days) < rules.min_history_days:
        return PriceAssessment(PriceVerdict.INSUFFICIENT_HISTORY)

    reference = Decimal(median(price for _, price in days)).quantize(_CENT)
    percent_below = ((reference - new_price) / reference * 100).quantize(_TENTH)

    lookback_start = today - timedelta(days=rules.inflation_lookback_days)
    recent = [(day, price) for day, price in days if day >= lookback_start]
    peak_on, peak = max(recent, key=lambda item: item[1]) if recent else (None, None)

    def verdict(kind: PriceVerdict) -> PriceAssessment:
        return PriceAssessment(kind, reference, percent_below, peak, peak_on)

    too_low = percent_below >= rules.suspicious_drop_percent
    too_high = -percent_below >= rules.suspicious_rise_percent
    if too_low or too_high:
        return verdict(PriceVerdict.SUSPICIOUS)
    if percent_below >= rules.discount_percent:
        return verdict(PriceVerdict.REAL_DISCOUNT)
    if (
        peak is not None
        and _was_inflated(peak, reference, rules)
        and _is_down_from(new_price, peak, rules)
    ):
        return verdict(PriceVerdict.FAKE_DISCOUNT)
    return verdict(PriceVerdict.NORMAL)


def _was_inflated(peak: Decimal, reference: Decimal, rules: InsightRules) -> bool:
    return peak >= reference * (1 + rules.inflation_percent / 100)


def _is_down_from(price: Decimal, peak: Decimal, rules: InsightRules) -> bool:
    return price <= peak * (1 - rules.discount_percent / 100)
