"""The real-products seeder, with the stores' pages faked."""

import asyncio

from fakes import FakePageSource, product_page
from price_monitor.scraping.fetcher import FetchError
from price_monitor.services.seed import REAL_PRODUCTS, RealProduct, seed_real_products
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.users import UserRepository

STORE_A = RealProduct("Store A", "https://a.example/p/1")
STORE_B = RealProduct("Store B", "https://b.example/p/2")


def _owner(session_factory) -> int:
    with session_factory.begin() as session:
        return UserRepository(session).ensure_owner(None).id


def test_tracks_each_page_skips_failures_and_can_run_again(session_factory) -> None:
    user_id = _owner(session_factory)
    source = FakePageSource(
        {STORE_A.url: product_page("1,299.00", name="Echo Dot"), STORE_B.url: FetchError("403")}
    )

    def seed():
        return asyncio.run(
            seed_real_products(
                session_factory, source, user_id=user_id, products=(STORE_A, STORE_B)
            )
        )

    first = seed()
    assert first[0].added is not None and first[0].added.name == "Echo Dot"
    assert first[1].added is None and first[1].problem == "403"

    second = seed()
    assert second[0].already_tracked
    with session_factory() as session:
        assert [s.product.name for s in ProductRepository(session).subscriptions_of(user_id)] == [
            "Echo Dot"
        ]


def test_the_list_is_real_store_pages() -> None:
    assert len(REAL_PRODUCTS) >= 5
    assert len({p.url for p in REAL_PRODUCTS}) == len(REAL_PRODUCTS)
    for product in REAL_PRODUCTS:
        assert product.url.startswith("https://www.")
        assert ".example" not in product.url
