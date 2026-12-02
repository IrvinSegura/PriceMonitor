"""Test doubles shared by the test suite."""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy.orm import Session

from price_monitor.services.notifications import NotificationError
from price_monitor.storage.models import Product, User
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.users import UserRepository


def product_page(
    price: str, *, name: str = "Laptop", currency: str | None = "MXN", image: str | None = None
) -> str:
    """A minimal product page with schema.org JSON-LD, like most large stores publish."""
    offer: dict[str, str] = {"price": price}
    if currency:
        offer["priceCurrency"] = currency
    data: dict[str, object] = {"@type": "Product", "name": name, "offers": offer}
    if image:
        data["image"] = image
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


class FakePageSource:
    """Stands in for PageFetcher.

    `pages` is what a plain download returns (an exception is raised instead of returned);
    `rendered` is what the headless browser returns. `calls` records ("fetch", None) and
    ("render", wait_for) in order."""

    def __init__(
        self,
        pages: dict[str, str | Exception] | None = None,
        rendered: dict[str, str] | None = None,
    ) -> None:
        self.pages: dict[str, str | Exception] = dict(pages or {})
        self.rendered: dict[str, str] = dict(rendered or {})
        self.calls: list[tuple[str, str | None]] = []

    @property
    def can_render(self) -> bool:
        return bool(self.rendered)

    @property
    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.calls]

    async def fetch(self, url: str) -> str:
        self.calls.append(("fetch", None))
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    async def render(self, url: str, *, wait_for: str | None = None) -> str:
        self.calls.append(("render", wait_for))
        return self.rendered[url]


class FakeNotifier:
    """Records what was sent; `chats` holds the chat of each message (None: the default)."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.chats: list[str | None] = []
        self.images: list[str | None] = []
        self.failing = False

    async def send(
        self, text: str, *, chat_id: str | None = None, image: str | None = None
    ) -> None:
        if self.failing:
            raise NotificationError("Telegram is down")
        self.sent.append(text)
        self.chats.append(chat_id)
        self.images.append(image)


def track(
    session: Session,
    *,
    name: str = "Laptop",
    url: str,
    target_price: Decimal | None = None,
    user: User | None = None,
) -> Product:
    """A product tracked by `user`, or by the owner (an admin without a Telegram chat)."""
    repository = ProductRepository(session)
    user = user or UserRepository(session).ensure_owner(None)
    product = repository.find_by_url(url) or repository.add(name=name, url=url)
    repository.subscribe(user.id, product, target_price=target_price)
    return product
