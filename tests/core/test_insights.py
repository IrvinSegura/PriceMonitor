from datetime import date, datetime, time, timedelta
from decimal import Decimal

from price_monitor.core.insights import (
    InsightRules,
    PricePoint,
    PriceVerdict,
    assess_price,
    daily_prices,
    in_currency,
)

TODAY = date(2026, 11, 17)
RULES = InsightRules()


def history(prices_by_days_ago: dict[int, str]) -> list[PricePoint]:
    """One check per listed day at noon; days not listed keep the previous price."""
    return [
        PricePoint(datetime.combine(TODAY - timedelta(days=ago), time(12)), Decimal(price))
        for ago, price in sorted(prices_by_days_ago.items(), reverse=True)
    ]


def steady(days: int, price: str, **changes: str) -> list[PricePoint]:
    """`days` of history at `price`; keyword `d<N>=price` overrides the price N days ago."""
    prices = {ago: price for ago in range(1, days + 1)}
    prices.update({int(key[1:]): value for key, value in changes.items()})
    return history(prices)


def test_daily_prices_carries_forward_and_keeps_last_check_of_the_day() -> None:
    points = [
        PricePoint(datetime(2026, 11, 1, 9), Decimal("100")),
        PricePoint(datetime(2026, 11, 1, 18), Decimal("90")),
        PricePoint(datetime(2026, 11, 4, 12), Decimal("120")),
    ]

    days = daily_prices(points, start=date(2026, 11, 2), end=date(2026, 11, 5))

    assert days == [
        (date(2026, 11, 2), Decimal("90")),  # seeded from the day before the window
        (date(2026, 11, 3), Decimal("90")),
        (date(2026, 11, 4), Decimal("120")),
        (date(2026, 11, 5), Decimal("120")),
    ]


def test_daily_prices_skips_days_before_the_first_check() -> None:
    points = [PricePoint(datetime(2026, 11, 4, 12), Decimal("50"))]

    assert daily_prices(points, start=date(2026, 11, 1), end=date(2026, 11, 5)) == [
        (date(2026, 11, 4), Decimal("50")),
        (date(2026, 11, 5), Decimal("50")),
    ]


def test_needs_enough_history() -> None:
    result = assess_price(Decimal("500"), steady(5, "1000"), today=TODAY, rules=RULES)

    assert result.verdict is PriceVerdict.INSUFFICIENT_HISTORY
    assert result.reference_price is None


def test_real_discount_is_below_the_usual_price() -> None:
    result = assess_price(Decimal("850"), steady(30, "1000"), today=TODAY, rules=RULES)

    assert result.verdict is PriceVerdict.REAL_DISCOUNT
    assert result.reference_price == Decimal("1000.00")
    assert result.percent_below_reference == Decimal("15.0")


def test_raised_then_lowered_back_is_a_fake_discount() -> None:
    raised = {f"d{ago}": "1300" for ago in range(2, 12)}

    result = assess_price(Decimal("1000"), steady(40, "1000", **raised), today=TODAY, rules=RULES)

    assert result.verdict is PriceVerdict.FAKE_DISCOUNT
    assert result.reference_price == Decimal("1000.00")  # the median ignores the short hike
    assert result.recent_peak == Decimal("1300")
    assert result.recent_peak_on == TODAY - timedelta(days=11)


def test_old_price_hike_is_not_blamed_on_todays_price() -> None:
    raised = {f"d{ago}": "1300" for ago in range(20, 26)}

    result = assess_price(Decimal("1000"), steady(40, "1000", **raised), today=TODAY, rules=RULES)

    assert result.verdict is PriceVerdict.NORMAL


def test_small_hike_is_not_a_fake_discount() -> None:
    result = assess_price(Decimal("1000"), steady(30, "1000", d1="1080"), today=TODAY, rules=RULES)

    assert result.verdict is PriceVerdict.NORMAL


def test_huge_drop_is_suspicious() -> None:
    result = assess_price(Decimal("99"), steady(30, "1000"), today=TODAY, rules=RULES)

    assert result.verdict is PriceVerdict.SUSPICIOUS


def test_huge_rise_is_suspicious_too() -> None:
    four_times = assess_price(Decimal("4000"), steady(30, "1000"), today=TODAY, rules=RULES)
    three_times = assess_price(Decimal("3000"), steady(30, "1000"), today=TODAY, rules=RULES)

    assert four_times.verdict is PriceVerdict.SUSPICIOUS
    assert four_times.percent_below_reference == Decimal("-300.0")
    assert three_times.verdict is PriceVerdict.NORMAL


def test_only_prices_in_the_same_currency_are_compared() -> None:
    at = datetime.combine(TODAY, time(12))
    points = [
        PricePoint(at, Decimal("1999"), "MXN"),
        PricePoint(at, Decimal("110"), "USD"),
        PricePoint(at, Decimal("1899"), None),
    ]

    assert [p.price for p in in_currency(points, "MXN")] == [Decimal("1999"), Decimal("1899")]
    assert len(in_currency(points, None)) == 3  # an unknown currency compares with any


def test_todays_checks_are_not_part_of_the_baseline() -> None:
    points = [*steady(30, "1000"), PricePoint(datetime.combine(TODAY, time(8)), Decimal("700"))]

    result = assess_price(Decimal("700"), points, today=TODAY, rules=RULES)

    assert result.reference_price == Decimal("1000.00")
    assert result.verdict is PriceVerdict.REAL_DISCOUNT
