"""The browser service: headless Chromium behind a small HTTP API, in a process (and, with
Docker Compose, a container) of its own. Start it with `price-monitor browser-service`.

The monitor and the dashboard send it the pages they need rendered (PM_BROWSER_SERVICE_URL)
and get the HTML back. It knows nothing else: no database, no Telegram, no sign-in secrets.
It renders through its own PageFetcher, so robots.txt, the per-store pace and the public
address rules apply here as they would in the monitor.

POST /render with {"url": ..., "wait_for": optional CSS selector}: 200 with the HTML, 422
with the reason as text when the page can't be rendered (it is shown to people as is), or
400 for a request that is not one. GET /health answers "ok".
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any, Protocol

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from price_monitor.config import Settings
from price_monitor.scraping.errors import FetchError

# A URL and a CSS selector: anything larger is not a render request.
_MAX_REQUEST_BYTES = 8 * 1024
_MAX_URL_CHARS = 2048
_MAX_SELECTOR_CHARS = 500


class Renderer(Protocol):
    async def render(self, url: str, *, wait_for: str | None = None) -> str: ...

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
    pages = asyncio.Semaphore(settings.max_browser_pages)
    waits_at_most = queue_seconds(settings)

    async def render(request: Request) -> Response:
        # JSON only: a page in a browser can't post that to here without asking first (CORS).
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return PlainTextResponse("Send the request as application/json", status_code=415)
        try:
            url, wait_for = _read_request(await _body(request))
        except ValueError as exc:
            return PlainTextResponse(str(exc), status_code=400)
        try:
            await asyncio.wait_for(pages.acquire(), waits_at_most)
        except TimeoutError:
            # Busy: answered now, before the client gives up and leaves a render to nobody.
            return PlainTextResponse("Every browser page is busy", status_code=503)
        try:
            html = await renderer.render(url, wait_for=wait_for)
        except FetchError as exc:
            return PlainTextResponse(str(exc), status_code=422)
        finally:
            pages.release()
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


def queue_seconds(settings: Settings) -> float:
    """How long a render waits for a free page: one whole render (the page, then its price)."""
    return settings.browser_timeout_seconds * 2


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
