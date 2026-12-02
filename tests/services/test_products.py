"""Adding products: a URL is shared by everyone who tracks it, so one user's choices must not
spoil it for the others."""

import pytest

from fakes import FakePageSource, product_page
from price_monitor.services import accounts
from price_monitor.services.products import InvalidInputError, add_product
from price_monitor.storage.models import User
from price_monitor.storage.repository import ProductRepository

URL = "https://store.example/p/1"
PAGE_WITH_DECOY = product_page("1299.00") + "<span class='decoy'>$1.00</span>"


async def test_a_users_selector_is_dropped_when_the_page_publishes_its_price(
    session_factory,
) -> None:
    user = accounts.ensure_owner(session_factory, "100")

    added = await add_product(
        session_factory,
        FakePageSource({URL: PAGE_WITH_DECOY}),
        user_id=user.id,
        url=URL,
        css_selector=".decoy",
        trusted=False,
    )

    assert added.extracted is not None and str(added.extracted.price) == "1299.00"
    with session_factory() as session:
        product = ProductRepository(session).find_by_url(URL)
        assert product is not None and product.css_selector is None


async def test_a_trusted_selector_is_kept(session_factory) -> None:
    user = accounts.ensure_owner(session_factory, "100")

    added = await add_product(
        session_factory,
        FakePageSource({URL: PAGE_WITH_DECOY}),
        user_id=user.id,
        url=URL,
        css_selector=".decoy",
    )

    assert added.extracted is not None and str(added.extracted.price) == "1.00"


async def test_an_unchecked_selector_from_a_user_is_refused(session_factory) -> None:
    user = accounts.ensure_owner(session_factory, "100")

    with pytest.raises(InvalidInputError, match="needs the page to be checked"):
        await add_product(
            session_factory,
            FakePageSource(),
            user_id=user.id,
            url=URL,
            css_selector=".decoy",
            check_page=False,
            trusted=False,
        )


def test_resuming_a_paused_broken_page_gives_it_the_full_time_again(session_factory) -> None:
    from datetime import timedelta

    from fakes import track
    from price_monitor.services.products import set_active
    from price_monitor.storage.models import utcnow

    paused_at = utcnow() - timedelta(days=45)  # paused for failing, long ago
    with session_factory.begin() as session:
        product = track(session, url=URL)
        product.failing_since = paused_at
        product.consecutive_failures = 40
        product_id = product.id
        ProductRepository(session).get_subscription(1, product_id).is_active = False

    set_active(session_factory, user_id=1, product_id=product_id, active=True)

    with session_factory() as session:
        resumed = ProductRepository(session).get(product_id)
        assert resumed.failing_since is not None
        assert resumed.failing_since > paused_at + timedelta(days=44)


class _RacingSource(FakePageSource):
    """Runs `meanwhile` while the page is being read, like another request at the same time."""

    def __init__(self, pages, meanwhile) -> None:
        super().__init__(pages)
        self._meanwhile = meanwhile

    async def fetch(self, url: str) -> str:
        self._meanwhile()
        return await super().fetch(url)


async def test_two_people_adding_the_same_new_page_at_once_both_track_it(
    session_factory, monkeypatch
) -> None:
    from fakes import track

    owner = accounts.ensure_owner(session_factory, "100")
    ana = accounts.create_user(session_factory, name="Ana", email="ana@example.com")
    add = ProductRepository.add

    def ana_saves_it_first(repository, **fields):
        # Ana's add commits between this one's lookup and its insert.
        monkeypatch.setattr(ProductRepository, "add", add)
        with session_factory.begin() as session:
            track(session, url=URL, user=session.get(User, ana.id))
        return add(repository, **fields)

    monkeypatch.setattr(ProductRepository, "add", ana_saves_it_first)

    added = await add_product(
        session_factory, FakePageSource({URL: product_page("1299.00")}), user_id=owner.id, url=URL
    )

    with session_factory() as session:
        repository = ProductRepository(session)
        assert repository.find_subscription(owner.id, added.id) is not None
        assert repository.find_subscription(ana.id, added.id) is not None


async def test_the_product_limit_holds_for_two_adds_at_once(session_factory) -> None:
    from fakes import track

    owner = accounts.ensure_owner(session_factory, "100")

    def another_add_finishes() -> None:
        with session_factory.begin() as session:
            track(session, url="https://store.example/p/2", user=session.get(User, owner.id))

    with pytest.raises(InvalidInputError, match="at most 1"):
        await add_product(
            session_factory,
            _RacingSource({URL: product_page("1299.00")}, another_add_finishes),
            user_id=owner.id,
            url=URL,
            max_products=1,
        )


async def test_at_the_limit_a_product_already_tracked_is_called_a_duplicate(
    session_factory,
) -> None:
    from price_monitor.storage.repository import DuplicateProductError

    owner = accounts.ensure_owner(session_factory, "100")
    source = FakePageSource({URL: product_page("1299.00")})
    await add_product(session_factory, source, user_id=owner.id, url=URL, max_products=1)

    with pytest.raises(DuplicateProductError, match="already track"):
        await add_product(session_factory, source, user_id=owner.id, url=URL, max_products=1)


async def test_a_page_read_with_a_selector_does_not_go_into_someone_elses_product(
    session_factory, monkeypatch
) -> None:
    from fakes import track

    owner = accounts.ensure_owner(session_factory, "100")
    ana = accounts.create_user(session_factory, name="Ana", email="ana@example.com")
    add = ProductRepository.add

    def ana_saves_it_first(repository, **fields):
        monkeypatch.setattr(ProductRepository, "add", add)
        with session_factory.begin() as session:  # without a selector, and not read yet
            track(session, url=URL, user=session.get(User, ana.id))
        return add(repository, **fields)

    monkeypatch.setattr(ProductRepository, "add", ana_saves_it_first)

    await add_product(
        session_factory,
        FakePageSource({URL: PAGE_WITH_DECOY}),
        user_id=owner.id,
        url=URL,
        css_selector=".decoy",  # an admin's selector: the decoy's $1.00
    )

    with session_factory() as session:
        repository = ProductRepository(session)
        product = repository.find_by_url(URL)
        assert product is not None and repository.latest_observation(product.id) is None
        assert repository.find_subscription(owner.id, product.id) is not None
