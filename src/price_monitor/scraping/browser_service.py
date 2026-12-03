"""The browser service: headless Chromium behind a small HTTP API, in a process (and, with
Docker Compose, a container) of its own. Start it with `price-monitor browser-service`.

The monitor and the dashboard send it the pages they need rendered (PM_BROWSER_SERVICE_URL)
and get the HTML back. It knows nothing else: no database, no Telegram, no sign-in secrets.
It renders through its own PageFetcher, so robots.txt, the per-store pace and the public
address rules apply here as they would in the monitor.

POST /render with {"url": ..., "wait_for": optional CSS selector}: 200 with the HTML, 422
with the reason as text when the page can't be rendered (it is shown to people as is), 400
for a request that is not one, 401 without the token (PM_BROWSER_SERVICE_TOKEN, when it is
set), 421 for a Host header other than this computer's (when it is not) and 503 when the
store's turn and a free page don't come within one render's time. A client that leaves stops
its render. GET /health answers "ok".
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
from collections.abc import AsyncIterator
from typing import Any, Protocol

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from price_monitor.config import BROWSER_TIMEOUTS_PER_RENDER, LOOPBACK_HOSTS, Settings
from price_monitor.scraping.errors import BrowserBusyError, FetchError

# A URL and a CSS selector: anything larger is not a render request.
_MAX_REQUEST_BYTES = 8 * 1024
_MAX_URL_CHARS = 2048
_MAX_SELECTOR_CHARS = 500


class Renderer(Protocol):
    """A PageFetcher: raises BrowserBusyError after `queue_seconds` without a free page."""

    async def render(
        self, url: str, *, wait_for: str | None = None, queue_seconds: float | None = None
    ) -> str: ...

    async def aclose(self) -> None: ...


def create_browser_app(settings: Settings, *, renderer: Renderer | None = None) -> Starlette:
    if renderer is None:
        from price_monitor.scraping.fetcher import PageFetcher

        # Its own browser, never another service's (should PM_BROWSER_SERVICE_URL be set).
        renderer = PageFetcher.from_settings(
            settings.model_copy(update={"browser_service_url": None})
        )

    # The monitor and the dashboard each send up to PM_MAX_BROWSER_PAGES renders at once, as
    # many as the service has pages: one may wait for a whole render before its own starts.
    # That wait covers robots.txt, the store's turn and a free page together, so every request
    # is answered within it and one render. A request held back by its store's pace holds no
    # page meanwhile, so it takes none from a request for another store.
    queue_seconds = page_wait_seconds(settings)
    token = settings.browser_service_token
    expected = f"Bearer {token.get_secret_value()}".encode() if token else None

    async def render(request: Request) -> Response:
        if expected is None:
            # No token: only this computer can reach it (see the browser-service command).
            # A web page whose domain was rebound to 127.0.0.1 still names its own host, and
            # so does one that took over a bare name like "browser-service" on the network.
            if _host_name(request.headers.get("host", "")) not in LOOPBACK_HOSTS:
                return PlainTextResponse("Unknown host", status_code=421)
        elif not hmac.compare_digest(request.headers.get("authorization", "").encode(), expected):
            return PlainTextResponse("Unauthorized", status_code=401)
        # JSON only: a page in a browser can't post that to here without asking first (CORS).
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return PlainTextResponse("Send the request as application/json", status_code=415)
        try:
            url, wait_for = _read_request(await _body(request))
        except ValueError as exc:
            return PlainTextResponse(str(exc), status_code=400)
        rendering = asyncio.create_task(render_page(url, wait_for))
        leaving = asyncio.create_task(_client_left(request))
        try:
            await asyncio.wait({rendering, leaving}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            # The render too, once the client left: nobody is waiting for this page any more,
            # so the browser is freed for the next one. Cancelling a finished task does nothing.
            leaving.cancel()
            rendering.cancel()
            await asyncio.gather(leaving, rendering, return_exceptions=True)
        if rendering.cancelled():
            return PlainTextResponse("The client left", status_code=499)
        return rendering.result()

    async def render_page(url: str, wait_for: str | None) -> Response:
        try:
            html = await renderer.render(url, wait_for=wait_for, queue_seconds=queue_seconds)
        except BrowserBusyError as exc:
            # Answered now, before the client gives up and leaves a render to nobody.
            return PlainTextResponse(str(exc), status_code=503)
        except FetchError as exc:
            return PlainTextResponse(str(exc), status_code=422)
        return Response(html, media_type="text/html; charset=utf-8")

    async def health(_request: Request) -> Response:
        return PlainTextResponse("ok")

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await renderer.aclose()

    return Starlette(
        routes=[
            Route("/render", render, methods=["POST"]),
            Route("/health", health, methods=["GET", "HEAD"]),
        ],
        lifespan=lifespan,
    )


def page_wait_seconds(settings: Settings) -> float:
    """How long a render waits for robots.txt, its store's turn and a free page together: one
    whole render (the page, then its price). The dashboard waits as long for its own page."""
    return settings.browser_timeout_seconds * BROWSER_TIMEOUTS_PER_RENDER


def _host_name(host: str) -> str:
    """The name in a Host header, without its port: "[::1]:8502" -> "::1"."""
    if host.startswith("["):
        return host[1:].partition("]")[0]
    return host.partition(":")[0].casefold()


async def _client_left(request: Request) -> None:
    """Returns once the client closes the connection. Call it only after the whole body was
    read: the only message left to receive then is the disconnect."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _body(request: Request) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _MAX_REQUEST_BYTES:
            raise ValueError("The request is too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _read_request(body: bytes) -> tuple[str, str | None]:
    """The URL and selector of a render request; ValueError when it is not one."""
    try:
        payload: Any = json.loads(body)
    except ValueError:
        raise ValueError("The request is not JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("The request is not a JSON object")
    url = payload.get("url")
    wait_for = payload.get("wait_for")
    if (
        not isinstance(url, str)
        or len(url) > _MAX_URL_CHARS
        or not url.startswith(("http://", "https://"))
    ):
        raise ValueError("url must be an http:// or https:// address")
    if wait_for is not None and (
        not isinstance(wait_for, str) or len(wait_for) > _MAX_SELECTOR_CHARS
    ):
        raise ValueError("wait_for must be a CSS selector")
    return url, wait_for or None
