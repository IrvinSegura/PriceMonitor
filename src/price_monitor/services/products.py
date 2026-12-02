"""Product actions shared by the command line, the Telegram bot and the dashboard."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from decimal import Decimal

import httpx
from sqlalchemy.orm import Session, sessionmaker

from price_monitor.core.money import MAX_PRICE, format_money
from price_monitor.errors import UserFacingError
from price_monitor.scraping.extractors import ExtractedPrice, PriceNotFoundError
from price_monitor.scraping.price_parser import parse_amount
from price_monitor.scraping.scraper import PageSource, ScrapeResult, scrape
from price_monitor.storage.models import Product, utcnow
from price_monitor.storage.repository import DuplicateProductError, ProductRepository


class InvalidInputError(UserFacingError, ValueError):
    pass


@dataclass(frozen=True)
class AddedProduct:
    id: int
    name: str
    extracted: ExtractedPrice | None  # None when the page was not checked
    rendered: bool
    target_price: Decimal | None = None
    image_url: str | None = None

    @property
    def target_already_met(self) -> bool:
        return (
            self.target_price is not None
            and self.extracted is not None
            and self.extracted.price <= self.target_price
        )


def validate_url(url: str) -> str:
    url = url.strip()
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise InvalidInputError("{url} is not a valid URL", url=repr(url)) from exc
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise InvalidInputError("The URL must start with http:// or https://")
    return url


def parse_target_price(text: str) -> Decimal:
    """The amount typed, read like prices on store pages: a separator followed by exactly three
    digits groups thousands, so "1,299.50", "1.299,50" and "150.000" all mean what they say."""
    amount = parse_amount(text)
    if amount is None:
        raise InvalidInputError(
            "{text} is not a valid amount; use a plain number like 1299.99", text=repr(text)
        )
    if amount <= 0:
        raise InvalidInputError("The target price must be greater than zero")
    if amount > MAX_PRICE:
        raise InvalidInputError(
            "The target price can be at most {max}", max=format_money(MAX_PRICE, None)
        )
    return amount


async def add_product(
    session_factory: sessionmaker[Session],
    source: PageSource,
    *,
    user_id: int,
    url: str,
    name: str | None = None,
    target_price: Decimal | None = None,
    css_selector: str | None = None,
    force_browser: bool = False,
    check_page: bool = True,
    max_products: int | None = None,
    trusted: bool = True,
) -> AddedProduct:
    """Starts tracking a product for one user.

    A URL someone else already tracks is shared: the user subscribes to the same product and
    sees its price history, with no new download. A new URL is read first, so a broken URL or
    selector is caught before it is saved. `max_products` caps how many one user can track.

    The first person to add a URL sets how everyone reads it. Unless `trusted` (an admin, or
    the command line), a CSS selector is only kept when the page was read and nothing else on
    it gives the price: otherwise one user could make everyone after them get a wrong price.

    Raises InvalidInputError, DuplicateProductError, FetchError or PriceNotFoundError."""
    url = validate_url(url)
    if not trusted and not check_page and css_selector:
        raise InvalidInputError("A CSS selector needs the page to be checked when it is added")

    # The database work runs in a worker thread: the bot and the checks share this event loop.
    async def subscribe_to_existing() -> AddedProduct | None:
        return await asyncio.to_thread(
            _subscribe_to_existing,
            session_factory,
            user_id=user_id,
            url=url,
            target_price=target_price,
            max_products=max_products,
        )

    # Checked before downloading, so a duplicate costs no request to the store.
    shared = await subscribe_to_existing()
    if shared is not None:
        return shared

    scraped: ScrapeResult | None = None
    if check_page and css_selector and not trusted:
        try:
            scraped = await scrape(source, url, None, needs_browser=force_browser)
            css_selector = None  # the page publishes its price: no selector needed
        except PriceNotFoundError:
            scraped = None
    if check_page and scraped is None:
        scraped = await scrape(source, url, css_selector, needs_browser=force_browser)
    extracted = scraped.extracted if scraped else None
    rendered = bool(scraped and scraped.rendered)

    try:
        return await asyncio.to_thread(
            _save_new_product,
            session_factory,
            user_id=user_id,
            url=url,
            name=name or (extracted.title if extracted else None) or url,
            css_selector=css_selector,
            needs_browser=force_browser or rendered,
            target_price=target_price,
            extracted=extracted,
            rendered=rendered,
            max_products=max_products,
        )
    except DuplicateProductError:
        # Someone else saved the same new URL while this page was read: subscribe to theirs.
        # A duplicate of this user's own (a double click) raises again from here.
        shared = await subscribe_to_existing()
        if shared is None:
            raise
        return shared


def _check_limit(
    repository: ProductRepository,
    user_id: int,
    max_products: int | None,
    product: Product | None,
) -> None:
    """Raises InvalidInputError when the user already tracks `max_products`. Counted under
    the user's lock, in the transaction that saves: two adds at once can't both pass. A
    product they already track is left to `subscribe`, which says so."""
    if max_products is None:
        return
    if product is not None and repository.find_subscription(user_id, product.id) is not None:
        return
    repository.lock_user(user_id)
    if repository.count_subscriptions(user_id) >= max_products:
        raise InvalidInputError(
            "You can track at most {count} products; remove one first", count=max_products
        )


def _subscribe_to_existing(
    session_factory: sessionmaker[Session],
    *,
    user_id: int,
    url: str,
    target_price: Decimal | None,
    max_products: int | None,
) -> AddedProduct | None:
    """Subscribes the user to the product at `url` when someone already tracks it; None
    when nobody does yet."""
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        existing = repository.find_by_url(url)
        _check_limit(repository, user_id, max_products, existing)
        if existing is None:
            return None
        repository.subscribe(user_id, existing, target_price=target_price)
        latest = repository.latest_observation(existing.id)
        extracted = (
            None if latest is None else ExtractedPrice(latest.price, latest.currency, latest.source)
        )
        return AddedProduct(
            existing.id, existing.name, extracted, False, target_price, existing.image_url
        )


def _save_new_product(
    session_factory: sessionmaker[Session],
    *,
    user_id: int,
    url: str,
    name: str,
    css_selector: str | None,
    needs_browser: bool,
    target_price: Decimal | None,
    extracted: ExtractedPrice | None,
    rendered: bool,
    max_products: int | None,
) -> AddedProduct:
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        # Someone may have added the same page while it was being read.
        existing = repository.find_by_url(url)
        # Counted again: another add of this user's may have finished while the page was read.
        _check_limit(repository, user_id, max_products, existing)
        product = existing or repository.add(
            name=name, url=url, css_selector=css_selector, needs_browser=needs_browser
        )
        repository.subscribe(user_id, product, target_price=target_price)
        # What was read only goes into a product read the same way: someone else's, saved
        # meanwhile with another selector, keeps its own readings.
        read_like_it = existing is None or existing.css_selector == css_selector
        if extracted and extracted.image and read_like_it:
            product.image_url = extracted.image
        if extracted and read_like_it:
            repository.record_observation(
                product,
                price=extracted.price,
                currency=extracted.currency,
                source=extracted.source,
                observed_at=utcnow(),
            )
        return AddedProduct(
            product.id, product.name, extracted, rendered, target_price, product.image_url
        )


# Changing a tracked product: the same rules from the command line, the bot and the dashboard

ALREADY_MET = "It is already at or below that: you'll get the alert on the next check."


@dataclass(frozen=True)
class ProductChange:
    """A product as it is after a change, for whoever made it to describe it."""

    id: int
    name: str
    url: str
    image_url: str | None
    price: Decimal | None = None  # the latest price, if any
    currency: str | None = None
    # The new target is already met: the alert comes on the next check.
    already_met: bool = False
    # Nobody tracks it any more, so its history was deleted too.
    deleted: bool = False


def _snapshot(
    repository: ProductRepository, product: Product, *, target_price: Decimal | None = None
) -> ProductChange:
    summary = repository.summaries(product_ids=[product.id]).get(product.id)
    price = summary.last_price if summary else None
    return ProductChange(
        product.id,
        product.name,
        product.url,
        product.image_url,
        price=price,
        currency=summary.last_currency if summary else None,
        already_met=target_price is not None and price is not None and price <= target_price,
    )


def find_product(
    sessions: sessionmaker[Session], *, user_id: int, product_id: int
) -> ProductChange:
    """One of the user's products. Raises ProductNotFoundError."""
    with sessions() as session:
        repository = ProductRepository(session)
        return _snapshot(repository, repository.get_subscription(user_id, product_id).product)


def set_target(
    sessions: sessionmaker[Session],
    *,
    user_id: int,
    product_id: int,
    target_price: Decimal | None,
) -> ProductChange:
    """Sets or clears (None) the user's target. Raises ProductNotFoundError."""
    with sessions.begin() as session:
        repository = ProductRepository(session)
        subscription = repository.get_subscription(user_id, product_id)
        repository.set_target_price(subscription, target_price)
        return _snapshot(repository, subscription.product, target_price=target_price)


def set_active(
    sessions: sessionmaker[Session], *, user_id: int, product_id: int, active: bool
) -> ProductChange:
    """Pauses or resumes the user's checks of a product. Raises ProductNotFoundError."""
    with sessions.begin() as session:
        repository = ProductRepository(session)
        subscription = repository.get_subscription(user_id, product_id)
        product = subscription.product
        if active and not subscription.is_active and product.failing_since is not None:
            # A page that still fails gets the full time again before it is paused anew,
            # however long it stayed paused; resuming what was not paused changes nothing.
            # Written first: the checker only pauses a product whose failing_since it read
            # is still there (see _pause_broken).
            repository.restart_failing_clock(product, utcnow())
        # Always written, even if it reads as already set: the ORM would skip an unchanged
        # value, and a pause committed meanwhile by the checker would then win.
        repository.set_active(subscription, active)
        return _snapshot(repository, product)


def set_browser(
    sessions: sessionmaker[Session], *, product_id: int, browser: bool
) -> ProductChange:
    """Whether a product is read with a browser. It is shared by everyone who tracks it, so
    only admins (and the command line) may call this. Raises ProductNotFoundError."""
    with sessions.begin() as session:
        repository = ProductRepository(session)
        product = repository.get(product_id)
        product.needs_browser = browser
        return _snapshot(repository, product)


def remove_product(
    sessions: sessionmaker[Session], *, user_id: int, product_id: int
) -> ProductChange:
    """Stops the user's tracking, with their target and alerts; the product and its history
    go too once nobody tracks it. Raises ProductNotFoundError."""
    with sessions.begin() as session:
        repository = ProductRepository(session)
        subscription = repository.get_subscription(user_id, product_id)
        before = _snapshot(repository, subscription.product)
        deleted = repository.unsubscribe(subscription)
    return replace(before, deleted=deleted)
