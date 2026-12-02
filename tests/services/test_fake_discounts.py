"""The checker with real price history: drop alerts must respect the usual price."""

from datetime import timedelta
from decimal import Decimal

import pytest

from fakes import product_page, track
from price_monitor.core.alerts import AlertReason
from price_monitor.core.insights import InsightRules, PriceVerdict
from price_monitor.services.checker import PriceChecker
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import ProductRepository

URL = "https://store.example/p/1"


@pytest.fixture
def checker(session_factory, source, notifier) -> PriceChecker:
    return PriceChecker(session_factory, source, notifier, rules=InsightRules())


def seed_history(
    session_factory, prices_by_days_ago: dict[int, str], target: str | None = None
) -> int:
    """Creates the product with one check per day, oldest first."""
    now = utcnow()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = track(session, url=URL, target_price=Decimal(target) if target else None)
        for days_ago, price in sorted(prices_by_days_ago.items(), reverse=True):
            repository.record_observation(
                product,
                price=Decimal(price),
                currency="MXN",
                source="test",
                observed_at=now - timedelta(days=days_ago),
            )
        return product.id


def usual_with_hike(hike_price: str, hike_days: range) -> dict[int, str]:
    prices = {days_ago: "1000" for days_ago in range(1, 41)}
    prices.update({days_ago: hike_price for days_ago in hike_days})
    return prices


async def test_fake_discount_replaces_the_drop_alert(
    checker, source, notifier, session_factory
) -> None:
    seed_history(session_factory, usual_with_hike("1300", range(1, 11)))
    source.pages[URL] = product_page("1000")

    [result] = await checker.check_all()

    assert result.verdict is PriceVerdict.FAKE_DISCOUNT
    assert result.reasons == (AlertReason.FAKE_DISCOUNT,)
    assert "Not a real discount" in notifier.sent[0]
    assert "raised to 1,300.00 MXN" in notifier.sent[0]


async def test_real_discount_says_how_far_below_usual(
    checker, source, notifier, session_factory
) -> None:
    seed_history(session_factory, {days_ago: "1000" for days_ago in range(1, 31)})
    source.pages[URL] = product_page("800")

    [result] = await checker.check_all()

    assert result.verdict is PriceVerdict.REAL_DISCOUNT
    assert result.reasons == (AlertReason.PRICE_DROP, AlertReason.LOWEST_EVER)
    assert "20.0% below its usual price of 1,000.00 MXN" in notifier.sent[0]


async def test_drop_back_to_usual_after_small_hike_stays_quiet(
    checker, source, notifier, session_factory
) -> None:
    seed_history(session_factory, usual_with_hike("1080", range(1, 2)))
    source.pages[URL] = product_page("1000")  # -7.4% vs the last check, but just the usual price

    [result] = await checker.check_all()

    assert result.verdict is PriceVerdict.NORMAL
    assert result.reasons == ()
    assert notifier.sent == []


async def test_target_alert_survives_a_fake_discount(
    checker, source, notifier, session_factory
) -> None:
    seed_history(session_factory, usual_with_hike("1300", range(1, 11)), target="1100")
    source.pages[URL] = product_page("1000")

    [result] = await checker.check_all()

    assert result.reasons == (AlertReason.TARGET_REACHED, AlertReason.FAKE_DISCOUNT)


async def test_suspicious_price_is_not_stored(checker, source, notifier, session_factory) -> None:
    product_id = seed_history(session_factory, {days_ago: "1000" for days_ago in range(1, 31)})
    source.pages[URL] = product_page("12")  # e.g. a selector that grabbed "12 monthly payments"

    [result] = await checker.check_all()

    assert result.verdict is PriceVerdict.SUSPICIOUS
    assert "probably a scraping error" in (result.error or "")
    assert notifier.sent == []
    with session_factory() as session:
        repository = ProductRepository(session)
        assert repository.latest_observation(product_id).price == Decimal("1000.00")
        assert repository.get(product_id).consecutive_failures == 1
