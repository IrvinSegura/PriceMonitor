"""Renders pages in the browser service (`price-monitor browser-service`) instead of in this
process.

Chromium runs whatever a store's page sends it. In its own container it has no database
password, no Telegram token and no way to reach the database: if a page ever broke out of
the browser, that is all it would find. The service applies the same robots.txt and address
rules as a local browser (see BrowserRenderer.render)."""

from __future__ import annotations

import httpx

from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.responses import read_capped

# A render takes up to twice PM_BROWSER_TIMEOUT_SECONDS (the page, then its price). The
# service waits at most as long for a free page (see browser_service.queue_seconds) and says
# it is busy past that, so an answer always comes within two renders and this margin.
_MARGIN_SECONDS = 30.0
# How much of the service's own explanation is shown when it can't render a page.
_MAX_ERROR_CHARS = 500


class RemoteBrowser:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._endpoint = f"{base_url.rstrip('/')}/render"
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds * 4 + _MARGIN_SECONDS, connect=10.0),
            follow_redirects=False,
            transport=transport,
        )

    async def render(self, url: str, *, wait_for: str | None = None) -> str:
        """HTML of `url` after its scripts ran, from the service. Raises FetchError."""
        try:
            async with self._client.stream(
                "POST", self._endpoint, json={"url": url, "wait_for": wait_for}
            ) as response:
                body = await read_capped(response, url)
        except httpx.TimeoutException as exc:
            raise FetchError("The browser service took too long to render the page") from exc
        except httpx.HTTPError as exc:
            raise FetchError(
                f"The browser service could not be reached ({type(exc).__name__})"
            ) from exc
        text = body.decode("utf-8", errors="replace")
        if response.status_code == 422:  # the service's own FetchError, worded for people
            raise FetchError(text[:_MAX_ERROR_CHARS] or f"The browser could not load {url}")
        if response.status_code == 503:
            raise FetchError("The browser service is busy; the page is read again later")
        if not response.is_success:
            raise FetchError(f"The browser service answered HTTP {response.status_code}")
        return text

    async def aclose(self) -> None:
        await self._client.aclose()
