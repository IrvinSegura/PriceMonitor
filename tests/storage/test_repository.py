import pytest

from price_monitor.storage.repository import DuplicateProductError, ProductRepository

URL = "https://store.example/p/1"


def test_a_url_added_by_another_process_meanwhile_is_a_duplicate(
    session_factory, monkeypatch
) -> None:
    with session_factory.begin() as session:
        ProductRepository(session).add(name="First", url=URL)
    # As if the other process inserted it right after this one checked.
    monkeypatch.setattr(ProductRepository, "find_by_url", lambda _self, _url: None)

    with pytest.raises(DuplicateProductError), session_factory.begin() as session:
        ProductRepository(session).add(name="Second", url=URL)

    with session_factory() as session:
        assert [p.name for p in ProductRepository(session).list_products()] == ["First"]


def test_compacting_drops_only_old_repeats_of_the_price_before(session_factory) -> None:
    from datetime import timedelta
    from decimal import Decimal

    from price_monitor.core.insights import daily_prices
    from price_monitor.storage.models import utcnow

    now = utcnow()
    readings = [  # (days ago, price, currency)
        (100, "100", "MXN"),
        (99, "100", "MXN"),  # repeat: dropped
        (98, "90", "MXN"),
        (97, "90", "MXN"),  # repeat: dropped
        (96, "90", "USD"),  # same number, other currency: kept
        (95, "100", None),
        (94, "100", None),  # repeat without a currency: dropped
        (2, "100", None),  # repeats too, but recent: kept
        (1, "100", None),
    ]
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = repository.add(name="Laptop", url=URL)
        other = repository.add(name="Mouse", url="https://store.example/p/2")
        for days, price, currency in readings:
            for each in (product, other):
                repository.record_observation(
                    each,
                    price=Decimal(price),
                    currency=currency,
                    source="json-ld",
                    observed_at=now - timedelta(days=days),
                )
        before = repository.price_points(product.id)
        summary = repository.summaries()[product.id]

    with session_factory.begin() as session:  # one product at a time, as maintenance does
        repository = ProductRepository(session)
        first = repository.compact_history(before=now - timedelta(days=90), product_id=product.id)
    assert first == 3
    with session_factory() as session:
        assert len(ProductRepository(session).price_points(other.id)) == 9  # left alone
    with session_factory.begin() as session:
        removed = ProductRepository(session).compact_history(before=now - timedelta(days=90))

    assert removed == 3  # what the first call left: the other product's three
    with session_factory() as session:
        repository = ProductRepository(session)
        after = repository.price_points(product.id)
        assert [(p.price, p.currency) for p in after] == [
            (Decimal("100"), "MXN"),
            (Decimal("90"), "MXN"),
            (Decimal("90"), "USD"),
            (Decimal("100"), None),
            (Decimal("100"), None),
            (Decimal("100"), None),
        ]
        span = {"start": (now - timedelta(days=101)).date(), "end": now.date()}
        assert daily_prices(after, **span) == daily_prices(before, **span)
        compacted = repository.summaries()[product.id]
        assert (compacted.lowest_price, compacted.highest_price, compacted.last_price) == (
            summary.lowest_price,
            summary.highest_price,
            summary.last_price,
        )


def test_compaction_can_skip_what_an_earlier_run_compacted(session_factory) -> None:
    from datetime import timedelta
    from decimal import Decimal

    from price_monitor.storage.models import utcnow

    now = utcnow()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = repository.add(name="Laptop", url=URL)
        for days in (300, 299, 298, 120, 119, 118):  # the same price every day
            repository.record_observation(
                product,
                price=Decimal("100"),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=days),
            )

    with session_factory.begin() as session:
        removed = ProductRepository(session).compact_history(
            before=now - timedelta(days=90), since=now - timedelta(days=150)
        )

    assert removed == 2  # 119 and 118; the old ones are left alone, and 120 opens the window


def test_price_points_of_many_products_match_one_at_a_time(session_factory) -> None:
    from datetime import timedelta
    from decimal import Decimal

    from price_monitor.storage.models import utcnow

    now = utcnow()
    since = now - timedelta(days=10)
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        laptop = repository.add(name="Laptop", url=URL)
        mouse = repository.add(name="Mouse", url="https://store.example/p/2")
        repository.add(name="Never read", url="https://store.example/p/3")
        # Out of time order on purpose: the price at the start is the latest before `since`.
        for product, days, price in [
            (laptop, 3, "90"),
            (laptop, 20, "100"),
            (laptop, 12, "95"),
            (mouse, 15, "10"),
            (mouse, 1, "12"),
        ]:
            repository.record_observation(
                product,
                price=Decimal(price),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=days),
            )
        ids = [laptop.id, mouse.id, laptop.id + 2]

    with session_factory() as session:
        repository = ProductRepository(session)
        together = repository.price_points_for(ids, since=since)
        one_by_one = {i: repository.price_points(i, since=since) for i in ids}

    assert together == {i: points for i, points in one_by_one.items() if points}
    assert [p.price for p in together[laptop.id]] == [Decimal("95"), Decimal("90")]
    assert repository.price_points_for([], since=since) == {}


def test_a_subscription_added_twice_at_once_is_a_duplicate(session_factory, monkeypatch) -> None:
    import pytest

    from price_monitor.storage.repository import DuplicateProductError
    from price_monitor.storage.users import UserRepository

    with session_factory.begin() as session:
        owner = UserRepository(session).ensure_owner(None)
        repository = ProductRepository(session)
        product = repository.add(name="Laptop", url=URL)
        repository.subscribe(owner.id, product)
        ids = owner.id, product.id

    with session_factory() as session:
        repository = ProductRepository(session)
        # The other request's subscription is not seen by the check, only by the database.
        monkeypatch.setattr(repository, "find_subscription", lambda *_args: None)
        with pytest.raises(DuplicateProductError, match="already track"):
            repository.subscribe(ids[0], repository.get(ids[1]))


def test_sqlite_runs_with_the_write_ahead_log(session_factory) -> None:
    from sqlalchemy import text

    with session_factory() as session:
        assert session.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert session.execute(text("PRAGMA busy_timeout")).scalar() == 15000
