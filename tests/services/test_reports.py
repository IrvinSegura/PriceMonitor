from datetime import datetime
from decimal import Decimal

import pytest

from price_monitor.core.insights import PricePoint
from price_monitor.services.reports import price_changes


def test_price_changes_drops_repeated_checks() -> None:
    def point(hour: int, price: str) -> PricePoint:
        return PricePoint(datetime(2026, 11, 17, hour), Decimal(price))

    points = [point(1, "10"), point(2, "10"), point(3, "9"), point(4, "9"), point(5, "10")]

    assert price_changes(points) == [point(1, "10"), point(3, "9"), point(5, "10")]


@pytest.mark.parametrize("window_days", [14, 60])
def test_points_read_in_one_go_give_the_same_report(session_factory, window_days) -> None:
    from datetime import timedelta

    from price_monitor.config import Settings
    from price_monitor.services.reports import build_report
    from price_monitor.storage.models import utcnow
    from price_monitor.storage.repository import ProductRepository
    from price_monitor.storage.users import UserRepository

    now = utcnow()
    with session_factory.begin() as session:
        user = UserRepository(session).add(name="Lu", chat_id="300")
        repository = ProductRepository(session)
        laptop = repository.add(name="Laptop", url="https://store.example/p/1")
        repository.subscribe(user.id, laptop)
        for days in range(45, 0, -1):
            repository.record_observation(
                laptop,
                price=Decimal(100 + days % 7),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=days),
            )
        user_id = user.id
    rules = Settings(min_history_days=7, reference_window_days=window_days).insight_rules()
    since = now - timedelta(days=30)

    with session_factory() as session:
        repository = ProductRepository(session)
        subscription = repository.subscriptions_of(user_id)[0]
        start = min(since, now - timedelta(days=window_days))
        points = repository.price_points_for([subscription.product_id], since=start)
        together = build_report(
            repository,
            subscription,
            now=now,
            rules=rules,
            since=since,
            window_points=points[subscription.product_id],
            with_alerts=False,
        )
        alone = build_report(
            repository, subscription, now=now, rules=rules, since=since, with_alerts=False
        )

    assert together == alone
    assert together.assessment is not None
