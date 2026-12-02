"""Reads a product's price: from the downloaded HTML first, from a browser render if needed."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from typing import Protocol

from price_monitor.scraping.browser import INSTALL_HINT
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.extractors import (
    ExtractedPrice,
    PriceNotFoundError,
    absolute_image_url,
    extract_price,
)

logger = logging.getLogger(__name__)

_ENABLE_BROWSER_HINT = f"install it with `{INSTALL_HINT}` and keep PM_BROWSER_FALLBACK=true"


class PageSource(Protocol):
    @property
    def can_render(self) -> bool: ...

    async def fetch(self, url: str) -> str: ...

    async def render(self, url: str, *, wait_for: str | None = None) -> str: ...


@dataclass(frozen=True)
class ScrapeResult:
    extracted: ExtractedPrice
    rendered: bool  # the price was only found after running the page's JavaScript


async def scrape(
    source: PageSource, url: str, css_selector: str | None, *, needs_browser: bool = False
) -> ScrapeResult:
    """Raises FetchError or PriceNotFoundError.

    The browser is only tried when the page downloads fine but has no price: never on HTTP
    errors, so it is not a way around a store that blocks the monitor."""
    if needs_browser:
        if not source.can_render:
            raise FetchError(
                f"This product needs a browser to read its price; {_ENABLE_BROWSER_HINT}"
            )
        return ScrapeResult(await _render_and_extract(source, url, css_selector), rendered=True)

    html = await source.fetch(url)
    try:
        # HTML parsing is CPU-bound; keep it off the event loop so other downloads keep flowing.
        return ScrapeResult(await _extract(html, css_selector, url), rendered=False)
    except PriceNotFoundError as exc:
        if not source.can_render:
            raise PriceNotFoundError(
                f"{exc}. If the store builds the price with JavaScript, a browser can read it; "
                f"{_ENABLE_BROWSER_HINT}"
            ) from exc
        logger.info("No price in the HTML of %s; rendering it in a browser", url)
        try:
            extracted = await _render_and_extract(source, url, css_selector)
        except PriceNotFoundError as rendered_exc:
            raise PriceNotFoundError(f"{rendered_exc} (also after rendering the page)") from exc
        return ScrapeResult(extracted, rendered=True)


async def _render_and_extract(
    source: PageSource, url: str, css_selector: str | None
) -> ExtractedPrice:
    html = await source.render(url, wait_for=css_selector)
    return await _extract(html, css_selector, url)


async def _extract(html: str, css_selector: str | None, url: str) -> ExtractedPrice:
    extracted = await asyncio.to_thread(extract_price, html, css_selector)
    return replace(extracted, image=absolute_image_url(url, extracted.image))
