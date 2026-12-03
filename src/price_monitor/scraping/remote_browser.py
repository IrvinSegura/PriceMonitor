"""Renders pages in the browser service (`price-monitor browser-service`) instead of in this
process.

Chromium runs whatever a store's page sends it. In its own container it has no database
password, no Telegram token and no way to reach the database: if a page ever broke out of
the browser, that is all it would find. The service applies the same robots.txt and address
rules as a local browser (see BrowserRenderer.render)."""

from __future__ import annotations

import ssl

import httpx

from price_monitor.config import BROWSER_TIMEOUTS_PER_RENDER, socket_path_of
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.responses import read_capped

# The service waits at most one render for robots.txt, the store's turn and a free page
# together (see browser_service.page_wait_seconds) and says it is busy past that, so an answer
# always comes within two renders and this margin.
_RENDERS_PER_ANSWER = 2
_MARGIN_SECONDS = 30.0
# How much of the service's own explanation is shown when it can't render a page.
_MAX_ERROR_CHARS = 500


# The host name sent over a Unix socket, where there is no host to name. A service on a
# socket always asks for the token, so it does not check this name.
_SOCKET_HOST = "http://browser-service"


class RemoteBrowser:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float,
        token: str | None = None,
        ca_file: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`base_url` is http(s)://host:port or unix:///path/to/socket (PM_BROWSER_SERVICE_URL).
        `ca_file` is the CA the service's certificate is checked against instead of the public
        ones (PM_BROWSER_SERVICE_CA_FILE); no other connection of this process trusts it."""
        socket_path = socket_path_of(base_url)
        if socket_path is not None:
            if transport is None:
                transport = httpx.AsyncHTTPTransport(uds=socket_path)
            base_url = _SOCKET_HOST
        self._endpoint = f"{base_url.rstrip('/')}/render"
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(_answer_seconds(timeout_seconds), connect=10.0),
            follow_redirects=False,
            headers={"Authorization": f"Bearer {token}"} if token else None,
            verify=ssl.create_default_context(cafile=ca_file) if ca_file else True,
            transport=transport,
        )

    async def render(self, url: str, *, wait_for: str | None = None) -> str:
        """HTML of `url` after its scripts ran, from the service. Raises FetchError.

        Cancelling it closes the connection, and the service then stops the render."""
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
        if response.status_code == 401:
            raise FetchError(
                "The browser service refused the request: check PM_BROWSER_SERVICE_TOKEN"
            )
        if response.status_code == 503:
            raise FetchError("The browser service is busy; try again later")
        if not response.is_success:
            raise FetchError(f"The browser service answered HTTP {response.status_code}")
        return text

    async def aclose(self) -> None:
        await self._client.aclose()


def _answer_seconds(browser_timeout_seconds: float) -> float:
    """How long the service may take to answer: its wait, then the render itself."""
    render = browser_timeout_seconds * BROWSER_TIMEOUTS_PER_RENDER
    return render * _RENDERS_PER_ANSWER + _MARGIN_SECONDS
