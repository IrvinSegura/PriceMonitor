import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest

from fakes import product_page, track
from price_monitor.core.alerts import AlertReason
from price_monitor.core.insights import InsightRules
from price_monitor.scraping.fetcher import FetchError
from price_monitor.services.checker import PriceChecker
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.users import UserRepository

URL = "https://store.example/p/1"
OWNER = 1  # the user `track` gives products to by default


@pytest.fixture
def product_id(session_factory) -> int:
    with session_factory.begin() as session:
        return track(session, url=URL, target_price=Decimal("15000")).id


@pytest.fixture
def checker(session_factory, source, notifier) -> PriceChecker:
    return PriceChecker(session_factory, source, notifier, rules=InsightRules())


async def test_records_prices_and_alerts_on_real_drops(
    checker, source, notifier, product_id
) -> None:
    source.pages[URL] = product_page("18000")
    [first] = await checker.check_all()
    assert first.price == Decimal("18000.00") and first.reasons == ()

    source.pages[URL] = product_page("17900")  # small drop, but a new lowest price
    [second] = await checker.check_all()
    assert second.reasons == (AlertReason.LOWEST_EVER,)

    source.pages[URL] = product_page("14500")  # crosses the target and drops > 5%
    [third] = await checker.check_all()
    assert set(third.reasons) == {
        AlertReason.TARGET_REACHED,
        AlertReason.PRICE_DROP,
        AlertReason.LOWEST_EVER,
    }

    source.pages[URL] = product_page("14500")  # unchanged: stays quiet
    [fourth] = await checker.check_all()
    assert fourth.reasons == ()

    assert len(notifier.sent) == 2
    assert "14,500.00 MXN" in notifier.sent[-1]


async def test_failures_are_recorded_without_stopping_the_round(
    checker, source, session_factory, product_id
) -> None:
    other_url = "https://other.example/p/2"
    with session_factory.begin() as session:
        track(session, name="Mouse", url=other_url)
    source.pages[URL] = FetchError("HTTP 404 for page")
    source.pages[other_url] = product_page("499")

    results = await checker.check_all()

    assert [result.error is None for result in results] == [False, True]
    with session_factory() as session:
        product = ProductRepository(session).get(product_id)
        assert product.consecutive_failures == 1
        assert product.last_error == "HTTP 404 for page"


async def test_undelivered_alerts_are_resent_next_round(
    checker, source, notifier, product_id
) -> None:
    source.pages[URL] = product_page("16000")
    await checker.check_all()

    notifier.failing = True
    source.pages[URL] = product_page("14000")
    await checker.check_all()
    assert notifier.sent == []

    notifier.failing = False
    await checker.check_all()
    assert len(notifier.sent) == 1
    assert "14,000.00 MXN" in notifier.sent[0]

    await checker.check_all()
    assert len(notifier.sent) == 1  # delivered alerts are not resent


async def test_paused_products_are_skipped(checker, source, session_factory, product_id) -> None:
    with session_factory.begin() as session:
        ProductRepository(session).get_subscription(OWNER, product_id).is_active = False

    assert await checker.check_all() == []


async def test_summaries_report_last_and_lowest_price(
    checker, source, session_factory, product_id
) -> None:
    for price in ("18000", "16000", "17000"):
        source.pages[URL] = product_page(price)
        await checker.check_all()

    with session_factory() as session:
        summary = ProductRepository(session).summaries()[product_id]

    assert summary.last_price == Decimal("17000.00")
    assert summary.lowest_price == Decimal("16000.00")
    assert summary.highest_price == Decimal("18000.00")
    assert summary.observation_count == 3


async def test_learns_that_a_product_needs_the_browser(
    checker, source, session_factory, product_id
) -> None:
    source.pages[URL] = "<html><div id='app'></div></html>"  # price comes from JavaScript
    source.rendered[URL] = product_page("18000")

    [first] = await checker.check_all()
    assert first.price == Decimal("18000.00") and first.error is None
    assert source.kinds == ["fetch", "render"]
    with session_factory() as session:
        assert ProductRepository(session).get(product_id).needs_browser

    source.calls.clear()
    await checker.check_all()
    assert source.kinds == ["render"]  # straight to the browser, no wasted download


async def test_missing_price_without_browser_explains_how_to_enable_it(
    checker, source, session_factory, product_id
) -> None:
    source.pages[URL] = "<html><div id='app'></div></html>"

    [result] = await checker.check_all()

    assert "playwright install chromium" in result.error
    with session_factory() as session:
        assert not ProductRepository(session).get(product_id).needs_browser


async def test_an_absurd_price_never_stops_the_round(
    checker, source, session_factory, product_id
) -> None:
    other_url = "https://store.example/p/2"
    with session_factory.begin() as session:
        track(session, name="Mouse", url=other_url)
    # A product ID or a phone number read as the price: far beyond any real price.
    source.pages[URL] = product_page("99999999999999999999")
    source.pages[other_url] = product_page("499")

    results = {result.product_name: result for result in await checker.check_all()}

    assert "No price found" in results["Laptop"].error
    assert results["Mouse"].price == Decimal("499.00")


async def test_an_unexpected_save_error_stays_with_its_product(
    checker, source, session_factory, product_id, monkeypatch
) -> None:
    other_url = "https://store.example/p/2"
    with session_factory.begin() as session:
        track(session, name="Mouse", url=other_url)
    source.pages[URL] = product_page("18000")
    source.pages[other_url] = product_page("499")
    original = ProductRepository.record_observation

    def explode_for_laptop(self, product, **kwargs):
        if product.name == "Laptop":
            raise RuntimeError("disk full")
        return original(self, product, **kwargs)

    monkeypatch.setattr(ProductRepository, "record_observation", explode_for_laptop)

    results = {result.product_name: result for result in await checker.check_all()}

    assert results["Laptop"].error == "Unexpected error: RuntimeError"
    assert results["Mouse"].price == Decimal("499.00")
    with session_factory() as session:
        assert ProductRepository(session).find_by_url(URL).consecutive_failures == 1


async def test_a_target_already_met_alerts_once_per_dip(
    checker, source, notifier, session_factory, product_id
) -> None:
    source.pages[URL] = product_page("18000")
    await checker.check_all()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        repository.set_target_price(
            repository.get_subscription(OWNER, product_id), Decimal("20000")
        )

    [met] = await checker.check_all()  # never crossed: the target was set above the price
    assert met.reasons == (AlertReason.TARGET_REACHED,)
    [quiet] = await checker.check_all()
    assert quiet.reasons == ()

    source.pages[URL] = product_page("21000")  # back above the target re-arms it
    await checker.check_all()
    source.pages[URL] = product_page("19000")
    [again] = await checker.check_all()
    assert AlertReason.TARGET_REACHED in again.reasons

    with session_factory.begin() as session:  # a new target deserves its own alert
        repository = ProductRepository(session)
        repository.set_target_price(
            repository.get_subscription(OWNER, product_id), Decimal("19500")
        )
    [new_target] = await checker.check_all()
    assert new_target.reasons == (AlertReason.TARGET_REACHED,)
    assert len(notifier.sent) == 3


async def test_alerts_undelivered_for_a_day_are_given_up(
    checker, source, notifier, session_factory, product_id
) -> None:
    source.pages[URL] = product_page("16000")
    await checker.check_all()
    notifier.failing = True
    source.pages[URL] = product_page("14000")
    await checker.check_all()

    with session_factory.begin() as session:
        [alert] = ProductRepository(session).recent_alerts(product_id, user_id=OWNER, limit=5)
        alert.created_at -= timedelta(days=2)

    notifier.failing = False
    await checker.check_all()
    assert notifier.sent == []  # too old to be useful: not sent late
    with session_factory() as session:
        [alert] = ProductRepository(session).recent_alerts(product_id, user_id=OWNER, limit=5)
        assert alert.gave_up_at is not None and alert.delivered_at is None


async def test_a_currency_switch_is_not_a_price_drop(
    checker, source, notifier, session_factory, product_id
) -> None:
    source.pages[URL] = product_page("18000", currency="MXN")
    await checker.check_all()
    source.pages[URL] = product_page("1000", currency="USD")  # far below the MXN target

    [switched] = await checker.check_all()

    assert switched.price == Decimal("1000.00") and switched.reasons == ()
    assert notifier.sent == []
    with session_factory() as session:
        summary = ProductRepository(session).summaries()[product_id]
    assert (summary.lowest_price, summary.highest_price) == (Decimal("1000.00"),) * 2
    assert summary.last_currency == "USD" and summary.observation_count == 2

    source.pages[URL] = product_page("900", currency="USD")  # compared within USD again
    [later] = await checker.check_all()
    assert AlertReason.LOWEST_EVER in later.reasons


async def test_a_price_four_times_the_usual_is_ignored(
    checker, source, session_factory, product_id
) -> None:
    now = utcnow()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = repository.get(product_id)
        for days_ago in range(10, 0, -1):
            repository.record_observation(
                product,
                price=Decimal("1000"),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=days_ago),
            )
    source.pages[URL] = product_page("100000")  # a product code read as a price

    [result] = await checker.check_all()

    assert result.price is None
    assert result.error is not None and "above its usual" in result.error


# Several users tracking the same product


@pytest.fixture
def two_users(session_factory, product_id) -> tuple[int, int]:
    """The owner (target 15,000) and Ana, chat 200, with her own target of 17,000."""
    with session_factory.begin() as session:
        ana = UserRepository(session).add(name="Ana", chat_id="200")
        repository = ProductRepository(session)
        repository.subscribe(ana.id, repository.get(product_id), target_price=Decimal("17000"))
        return OWNER, ana.id


async def test_one_download_with_alerts_for_each_users_target(
    checker, source, notifier, session_factory, product_id, two_users
) -> None:
    owner, ana = two_users
    source.pages[URL] = product_page("18000")
    await checker.check_all()

    source.pages[URL] = product_page("16500")  # below Ana's target, not the owner's
    [result] = await checker.check_all()

    assert source.kinds == ["fetch", "fetch"]  # one download per round, not one per user
    assert AlertReason.TARGET_REACHED in result.reasons_for(ana)
    assert AlertReason.TARGET_REACHED not in result.reasons_for(owner)
    # Both get the drop; only Ana's message is about her target, and it goes to her chat.
    assert notifier.chats == [None, "200"]
    assert "17,000" in notifier.sent[1] and "17,000" not in notifier.sent[0]
    with session_factory() as session:
        repository = ProductRepository(session)
        assert len(repository.recent_alerts(product_id, user_id=ana, limit=5)) == 1
        assert len(repository.recent_alerts(product_id, user_id=owner, limit=5)) == 1


async def test_a_paused_or_blocked_user_gets_nothing(
    checker, source, notifier, session_factory, product_id, two_users
) -> None:
    owner, ana = two_users
    with session_factory.begin() as session:
        ProductRepository(session).get_subscription(owner, product_id).is_active = False
    source.pages[URL] = product_page("18000")
    await checker.check_all()
    source.pages[URL] = product_page("14000")
    await checker.check_all()
    assert notifier.chats == ["200"]  # only Ana's subscription is active

    with session_factory.begin() as session:
        UserRepository(session).get(ana).is_blocked = True
    assert await checker.check_all() == []  # nobody left to check it for


async def test_checking_for_one_user_only_covers_their_products(
    checker, source, session_factory, product_id, two_users
) -> None:
    owner, ana = two_users
    other_url = "https://other.example/p/2"
    with session_factory.begin() as session:
        track(session, name="Mouse", url=other_url)  # the owner's only
    source.pages[URL] = product_page("18000")
    source.pages[other_url] = product_page("499")

    assert [r.product_name for r in await checker.check_all(user_id=ana)] == ["Laptop"]
    assert len(await checker.check_all(user_id=owner)) == 2


async def test_a_product_that_keeps_failing_is_told_once_and_again_when_it_is_back(
    session_factory, source, notifier, product_id
) -> None:
    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), failure_alert_after=3
    )
    source.pages[URL] = product_page("18000")
    await checker.check_all()

    source.pages[URL] = FetchError("HTTP 404 for page")
    for _ in range(2):
        await checker.check_all()
    assert notifier.sent == []  # one or two failures are often a hiccup

    for _ in range(3):
        await checker.check_all()
        rewind(session_factory, product_id, timedelta(hours=4))
    [failing] = notifier.sent  # the third failure tells, the fourth and fifth don't
    assert failing.splitlines()[0] == "⚠️ Can't read the price of <b>Laptop</b>"
    assert "The last 3 checks failed: HTTP 404 for page" in failing

    source.pages[URL] = product_page("17900")
    rewind(session_factory, product_id, timedelta(hours=4))  # past its backoff
    await checker.check_all()
    back = notifier.sent[1]  # before the alert about the new lowest price
    assert back.splitlines()[0] == "✅ The price can be read again for <b>Laptop</b>"
    assert "17,900.00 MXN" in back

    source.pages[URL] = product_page("17900")
    await checker.check_all()
    assert len(notifier.sent) == 3  # back to normal: nothing more to say


async def test_a_short_failure_says_nothing_when_it_recovers(
    checker, source, notifier, product_id
) -> None:
    source.pages[URL] = FetchError("Timeout")
    await checker.check_all()
    source.pages[URL] = product_page("18000")
    await checker.check_all()

    assert notifier.sent == []


async def test_failure_news_goes_to_every_active_subscriber(
    session_factory, source, notifier, product_id, two_users
) -> None:
    owner, _ana = two_users
    with session_factory.begin() as session:
        ProductRepository(session).get_subscription(owner, product_id).is_active = False
    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), failure_alert_after=1
    )
    source.pages[URL] = FetchError("HTTP 500 for page")

    await checker.check_all()

    assert notifier.chats == ["200"]  # the owner paused it, so only Ana hears


async def test_an_absurd_price_counts_as_a_failure_to_tell(
    session_factory, source, notifier, product_id
) -> None:
    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), failure_alert_after=1
    )
    now = utcnow()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = repository.get(product_id)
        for days in range(10):
            repository.record_observation(
                product,
                price=Decimal("18000"),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=days + 1),
            )
    source.pages[URL] = product_page("18")  # a selector that grabbed the wrong number

    await checker.check_all()

    [told] = notifier.sent
    assert "probably a scraping error" in told


async def test_failure_news_never_stops_the_round(
    session_factory, source, notifier, product_id
) -> None:
    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), failure_alert_after=1
    )
    notifier.failing = True
    source.pages[URL] = FetchError("HTTP 404 for page")

    [result] = await checker.check_all()

    assert result.error == "HTTP 404 for page"
    with session_factory() as session:
        assert ProductRepository(session).get(product_id).consecutive_failures == 1


async def test_alerts_and_notices_carry_the_product_photo(
    session_factory, source, notifier, product_id
) -> None:
    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), failure_alert_after=1
    )
    source.pages[URL] = product_page("18000", image="/img/old.jpg")
    await checker.check_all()
    source.pages[URL] = product_page("14000", image="/img/new.jpg")  # the store changed it
    await checker.check_all()
    source.pages[URL] = FetchError("HTTP 404 for page")
    await checker.check_all()

    new = "https://store.example/img/new.jpg"
    assert notifier.images == [new, new]  # the target alert, then "can't read the price"
    with session_factory() as session:
        assert ProductRepository(session).get(product_id).image_url == new


async def test_a_page_without_a_photo_keeps_the_one_already_known(
    checker, source, session_factory, product_id
) -> None:
    source.pages[URL] = product_page("18000", image="/img/1.jpg")
    await checker.check_all()
    source.pages[URL] = product_page("18000")
    await checker.check_all()

    with session_factory() as session:
        image = ProductRepository(session).get(product_id).image_url
    assert image == "https://store.example/img/1.jpg"


def rewind(session_factory, product_id: int, delta: timedelta) -> None:
    """Moves the product's past back by `delta`, as if that much time had gone by."""
    with session_factory.begin() as session:
        product = ProductRepository(session).get(product_id)
        for name in ("last_checked_at", "suspect_since", "baseline_since", "failing_since"):
            value = getattr(product, name)
            if value is not None:
                setattr(product, name, value - delta)
        for observation in product.observations:
            observation.observed_at -= delta


def usual_price(session_factory, product_id: int, price: str, *, days: int = 30) -> None:
    """A month of daily checks at `price`."""
    now = utcnow()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = repository.get(product_id)
        for day in range(days, 0, -1):
            repository.record_observation(
                product,
                price=Decimal(price),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=day),
            )


# A far-off price that lasts


async def test_a_far_off_price_that_lasts_a_day_becomes_the_new_price(
    checker, source, notifier, session_factory, product_id
) -> None:
    usual_price(session_factory, product_id, "100")  # a pre-order placeholder
    source.pages[URL] = product_page("15000")  # the real price, from now on

    [first] = await checker.check_all()
    assert first.error and "probably a scraping error" in first.error
    rewind(session_factory, product_id, timedelta(hours=12))
    [half_a_day] = await checker.check_all()
    assert half_a_day.error  # not long enough to tell it from a misread
    rewind(session_factory, product_id, timedelta(hours=13))

    [accepted] = await checker.check_all()
    assert accepted.error is None and accepted.price == Decimal("15000.00")
    assert accepted.reasons == ()  # it is news, not a deal: no alert on this reading
    [news] = notifier.sent
    assert news.splitlines()[0] == "🔁 New price for <b>Laptop</b>"
    assert "15,000.00 MXN" in news and "100.00 MXN" in news

    rewind(session_factory, product_id, timedelta(hours=1))
    [next_round] = await checker.check_all()  # compared with the new price, not the old one
    assert next_round.error is None
    assert next_round.reasons == (AlertReason.TARGET_REACHED,)  # the target is 15,000


async def test_a_far_off_price_must_hold_steady_to_be_accepted(
    checker, source, session_factory, product_id
) -> None:
    usual_price(session_factory, product_id, "100")

    source.pages[URL] = product_page("15000")
    await checker.check_all()
    rewind(session_factory, product_id, timedelta(hours=25))
    source.pages[URL] = product_page("30000")  # another far-off price: the wait starts over
    [moved] = await checker.check_all()
    assert moved.error

    rewind(session_factory, product_id, timedelta(hours=25))
    [settled] = await checker.check_all()
    assert settled.error is None and settled.price == Decimal("30000.00")


async def test_a_usual_reading_forgets_the_far_off_price(
    checker, source, session_factory, product_id
) -> None:
    usual_price(session_factory, product_id, "100")

    source.pages[URL] = product_page("15000")
    await checker.check_all()
    source.pages[URL] = product_page("100")  # it was a misread after all
    await checker.check_all()
    rewind(session_factory, product_id, timedelta(hours=25))
    source.pages[URL] = product_page("15000")

    [again] = await checker.check_all()
    assert again.error  # a new day to wait, not the old one


# Products that keep failing


async def test_a_failing_product_is_checked_less_and_less_often(
    session_factory, source, notifier, product_id
) -> None:
    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), failure_alert_after=1
    )
    source.pages[URL] = FetchError("HTTP 404 for page")

    def downloads() -> int:
        return len(source.calls)

    await checker.check_all()
    assert downloads() == 1
    assert await checker.check_all() == []  # next one in an hour

    rewind(session_factory, product_id, timedelta(hours=1))
    await checker.check_all()
    assert downloads() == 2

    rewind(session_factory, product_id, timedelta(hours=1))
    assert await checker.check_all() == []  # now every two hours
    rewind(session_factory, product_id, timedelta(hours=1))
    await checker.check_all()
    assert downloads() == 3

    for _ in range(10):  # never longer than a day
        rewind(session_factory, product_id, timedelta(hours=24))
        await checker.check_all()
    assert downloads() == 13

    await checker.check_all(user_id=OWNER)  # someone asking checks it now
    assert downloads() == 14


async def test_a_product_broken_for_weeks_is_paused_and_its_people_told(
    session_factory, source, notifier, product_id, two_users
) -> None:
    checker = PriceChecker(
        session_factory,
        source,
        notifier,
        rules=InsightRules(),
        failure_alert_after=1,
        pause_failing_after_days=30,
    )
    source.pages[URL] = FetchError("HTTP 404 for page")
    await checker.check_all()
    rewind(session_factory, product_id, timedelta(days=29))
    await checker.check_all()
    assert len(notifier.sent) == 2  # "can't read it" for each of the two people

    rewind(session_factory, product_id, timedelta(days=1))
    await checker.check_all()

    paused = notifier.sent[2:]
    assert len(paused) == 2
    assert paused[0].splitlines()[0] == "⏸ Paused <b>Laptop</b>"
    assert "could not be read for 30 days" in paused[0]
    with session_factory() as session:
        repository = ProductRepository(session)
        assert repository.active_subscriptions(product_id) == []
    rewind(session_factory, product_id, timedelta(days=1))
    assert await checker.check_all() == []  # no more downloads of a dead page

    # Resumed by someone: it gets the full time again, not paused on the next failure.
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        repository.get_subscription(OWNER, product_id).is_active = True
    await checker.check_all()
    assert len(notifier.sent) == 4


async def test_with_the_bot_someone_without_telegram_is_told_nothing_until_they_connect(
    source, notifier, session_factory, product_id
) -> None:
    """Their alert must never reach the owner's chat, which the notifier falls back to."""
    checker = PriceChecker(session_factory, source, notifier, rules=InsightRules(), needs_chat=True)
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        repository.get_subscription(OWNER, product_id).is_active = False
        bea = UserRepository(session).add(name="Bea", chat_id=None)
        repository.subscribe(bea.id, repository.get(product_id), target_price=Decimal("15000"))
        bea_id = bea.id
    source.pages[URL] = product_page("18000")
    await checker.check_all()
    source.pages[URL] = product_page("14000")
    [result] = await checker.check_all()

    assert result.reasons_for(bea_id)  # recorded on the dashboard
    assert notifier.sent == []

    with session_factory.begin() as session:
        UserRepository(session).get(bea_id).telegram_chat_id = "300"
    await checker.check_all()  # the next round sends what waited
    assert notifier.chats == ["300"]


# Two processes on one database


async def test_only_one_process_checks_at_a_time(
    checker, source, notifier, session_factory, product_id, monkeypatch
) -> None:
    from price_monitor.services import checker as checker_module
    from price_monitor.services import round_lease
    from price_monitor.storage.status import ROUND_LEASE, StatusRepository

    monkeypatch.setattr(round_lease, "WAIT_SECONDS", 0.0)
    source.pages[URL] = product_page("14000")  # below the target: it would alert
    now = utcnow()
    with session_factory.begin() as session:  # another process is in the middle of a round
        assert StatusRepository(session).claim(ROUND_LEASE, now=now, free_before=now)

    assert await checker.check_all() == []
    busy = await checker.check_one(product_id)
    assert busy.error == checker_module.BUSY_ERROR
    assert notifier.sent == []

    with session_factory.begin() as session:  # it finished
        StatusRepository(session).release(ROUND_LEASE, held_at=now)
    [result] = await checker.check_all()
    assert AlertReason.TARGET_REACHED in result.reasons
    [again] = await checker.check_all()  # the lease was let go after the round
    assert again.error is None


async def test_a_round_stops_when_another_process_takes_its_lease_over(
    checker, source, notifier, session_factory, product_id, monkeypatch
) -> None:
    from price_monitor.services import checker as checker_module
    from price_monitor.services import round_lease
    from price_monitor.storage.status import ROUND_LEASE, StatusRepository

    monkeypatch.setattr(round_lease, "RENEW_SECONDS", 0.01)
    other_url = "https://store.example/p/2"
    with session_factory.begin() as session:
        track(session, url=other_url, target_price=Decimal("15000"))
    source.pages[URL] = source.pages[other_url] = product_page("14000")  # both would alert
    process = checker._process_safely

    async def then_lose_the_lease(target, scraped):
        result = await process(target, scraped)
        # This process stalled; another took the expired lease.
        with session_factory.begin() as session:
            StatusRepository(session).set(ROUND_LEASE, utcnow() + timedelta(seconds=1))
        for _ in range(200):  # the background renewal finds out
            if checker._lease.lost:
                break
            await asyncio.sleep(0.01)
        assert checker._lease.lost
        return result

    monkeypatch.setattr(checker, "_process_safely", then_lose_the_lease)

    results = await checker.check_all()

    assert sorted(result.error is None for result in results) == [False, True]
    assert [r.error for r in results if r.error] == [checker_module.BUSY_ERROR]
    assert len(notifier.sent) == 1  # only the product saved before the lease was lost


async def test_nothing_is_saved_once_the_lease_is_lost_between_renewals(
    checker, source, notifier, session_factory, product_id, monkeypatch
) -> None:
    from price_monitor.services import checker as checker_module
    from price_monitor.services import round_lease
    from price_monitor.storage.status import ROUND_LEASE, StatusRepository

    # Renewals are a minute apart: the lease is lost before the next one would notice.
    monkeypatch.setattr(round_lease, "RENEW_SECONDS", 3600.0)
    other_url = "https://store.example/p/2"
    with session_factory.begin() as session:
        track(session, url=other_url, target_price=Decimal("15000"))
    source.pages[URL] = source.pages[other_url] = product_page("14000")  # both would alert
    process = checker._process_safely

    async def then_lose_the_lease(target, scraped):
        result = await process(target, scraped)
        if result.error is None:
            later = utcnow()
            with session_factory.begin() as session:
                status = StatusRepository(session)
                status.release(ROUND_LEASE, held_at=checker._lease.held_at)
                assert status.claim(ROUND_LEASE, now=later, free_before=later)
        return result

    monkeypatch.setattr(checker, "_process_safely", then_lose_the_lease)

    results = await checker.check_all()

    assert [r.error for r in results if r.error] == [checker_module.BUSY_ERROR]
    assert len(notifier.sent) == 1  # the second product was neither saved nor alerted on


async def test_a_lease_left_by_a_stopped_process_expires(
    checker, source, session_factory, product_id
) -> None:
    from price_monitor.services.round_lease import ROUND_LEASE_TIMEOUT
    from price_monitor.storage.status import ROUND_LEASE, StatusRepository

    long_ago = utcnow() - ROUND_LEASE_TIMEOUT - timedelta(minutes=1)
    with session_factory.begin() as session:
        StatusRepository(session).claim(ROUND_LEASE, now=long_ago, free_before=long_ago)
    source.pages[URL] = product_page("18000")

    [result] = await checker.check_all()

    assert result.price == Decimal("18000.00")


async def test_an_alert_sent_but_not_marked_is_no_failure_of_the_product(
    checker, source, notifier, session_factory, product_id, monkeypatch
) -> None:
    def locked(_alert_id: int) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(checker, "_mark_delivered", locked)
    source.pages[URL] = product_page("14000")

    [result] = await checker.check_all()

    assert result.error is None and len(notifier.sent) == 1
    with session_factory() as session:
        assert ProductRepository(session).get(product_id).consecutive_failures == 0


async def test_a_round_goes_on_when_its_start_cannot_be_marked(
    checker, source, notifier, product_id, monkeypatch
) -> None:
    def locked(_name, _at) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(checker, "_set_mark", locked)
    source.pages[URL] = product_page("14000")

    [result] = await checker.check_all()

    assert result.error is None and len(notifier.sent) == 1


async def test_pending_alerts_are_not_resent_once_the_lease_is_lost(
    checker, source, notifier, product_id, monkeypatch
) -> None:
    source.pages[URL] = product_page("14000")
    notifier.failing = True
    await checker.check_all()  # stored, not delivered
    notifier.failing = False
    monkeypatch.setattr(checker._lease, "renew", lambda **_: False)  # another process holds it

    await checker.check_all()
    assert notifier.sent == []

    monkeypatch.undo()
    await checker.check_all()
    assert len(notifier.sent) == 1


def test_a_resume_is_not_undone_by_a_pause_at_the_same_time(session_factory, product_id) -> None:
    from price_monitor.services.products import set_active

    failing_since = utcnow() - timedelta(days=31)
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        repository.get(product_id).failing_since = failing_since
        repository.get_subscription(OWNER, product_id).is_active = False  # paused earlier
    with session_factory.begin() as session:  # the checker, about to pause it
        repository = ProductRepository(session)
        product = repository.get(product_id)
        set_active(session_factory, user_id=OWNER, product_id=product_id, active=True)
        assert not repository.pause_failing(product, failing_since=failing_since, at=utcnow())

    with session_factory() as session:
        [subscription] = ProductRepository(session).active_subscriptions(product_id)
        assert subscription.user_id == OWNER


def test_a_broken_page_is_paused_for_everyone_but_blocked_users(
    session_factory, product_id, two_users
) -> None:
    owner, ana = two_users
    failing_since = utcnow() - timedelta(days=31)
    with session_factory.begin() as session:
        ProductRepository(session).get(product_id).failing_since = failing_since
        UserRepository(session).get(ana).is_blocked = True
    now = utcnow()

    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = repository.get(product_id)
        assert repository.pause_failing(product, failing_since=failing_since, at=now)

    with session_factory() as session:
        repository = ProductRepository(session)
        assert repository.get(product_id).failing_since == now  # the full time again
        assert not repository.get_subscription(owner, product_id).is_active
        assert repository.get_subscription(ana, product_id).is_active  # left as it was


def test_resuming_what_was_not_paused_keeps_the_failing_clock(session_factory, product_id) -> None:
    from price_monitor.services.products import set_active

    failing_since = utcnow() - timedelta(days=29)
    with session_factory.begin() as session:
        ProductRepository(session).get(product_id).failing_since = failing_since

    set_active(session_factory, user_id=OWNER, product_id=product_id, active=True)

    with session_factory() as session:
        assert ProductRepository(session).get(product_id).failing_since == failing_since


async def test_the_lease_is_released_even_when_a_renewal_is_still_running(
    checker, source, session_factory, product_id, monkeypatch
) -> None:
    import time

    from price_monitor.services import round_lease
    from price_monitor.storage.status import ROUND_LEASE, StatusRepository

    monkeypatch.setattr(round_lease, "RENEW_SECONDS", 0.01)
    renew = checker._lease.renew

    def slow_renewal(**options) -> bool:
        time.sleep(0.2)  # a database that makes the write wait
        return renew(**options)

    monkeypatch.setattr(checker._lease, "renew", slow_renewal)
    scrape = checker._scrape

    async def slow_scrape(target):
        await asyncio.sleep(0.05)  # the round ends while a renewal is in its thread
        return await scrape(target)

    monkeypatch.setattr(checker, "_scrape", slow_scrape)
    source.pages[URL] = product_page("18000")

    await checker.check_all()

    assert checker._lease.held_at is None
    with session_factory() as session:
        assert StatusRepository(session).get(ROUND_LEASE) is None
