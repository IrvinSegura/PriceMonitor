"""Polite, concurrent page downloader: per-host spacing, retries with backoff and robots.txt.

robots.txt follows RFC 9309: a missing file (4xx) allows everything, an unreachable one
(5xx, 429, network error) allows nothing until it can be read again, and the rules are read
again after a day. Redirects are followed one hop at a time so every hop is checked too.

Pages that build their price with JavaScript can also be rendered in a headless browser,
here or in the browser service (see remote_browser.py), under the same robots.txt and
per-host rules."""

from __future__ import annotations

import asyncio
import logging
import math
import socket
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.robotparser import RobotFileParser

import httpx

from price_monitor.config import Settings
from price_monitor.scraping.addresses import PublicAddressGuard, pinned_transport
from price_monitor.scraping.browser import INSTALL_HINT, BrowserRenderer, playwright_installed
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.remote_browser import RemoteBrowser
from price_monitor.scraping.responses import MAX_RESPONSE_BYTES, read_capped

logger = logging.getLogger(__name__)

ROBOTS_USER_AGENT = "price-monitor"
_RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
_MAX_RETRY_AFTER_SECONDS = 60.0
_MAX_REDIRECTS = 10
# RFC 9309 asks crawlers to read at least 500 KiB of robots.txt; a site can't make us read more.
ROBOTS_MAX_BYTES = 512 * 1024
# How long robots.txt rules are trusted, and how soon an unreachable one is tried again.
ROBOTS_CACHE_SECONDS = 24 * 3600.0
ROBOTS_RETRY_SECONDS = 600.0


@dataclass(frozen=True)
class _RobotsRules:
    expires_at: float
    parser: RobotFileParser | None = None  # None: no rules published, everything allowed
    unreachable: str | None = None  # why robots.txt could not be read: nothing allowed

    def check(self, url: str, origin: str) -> None:
        if self.unreachable is not None:
            raise FetchError(
                f"robots.txt of {origin} could not be read ({self.unreachable}); "
                "nothing is fetched there until it can be"
            )
        if self.parser is not None and not self.parser.can_fetch(ROBOTS_USER_AGENT, url):
            raise FetchError(f"robots.txt disallows fetching {url}")


__all__ = ["MAX_RESPONSE_BYTES", "FetchError", "PageFetcher"]


class PageFetcher:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout_seconds: float,
        max_concurrency: int,
        min_seconds_between_same_host: float,
        max_attempts: int,
        respect_robots_txt: bool,
        browser: BrowserRenderer | None = None,
        remote_browser: RemoteBrowser | None = None,
        max_browser_pages: int = 2,
        public_only: bool = False,
        address_guard: PublicAddressGuard | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # With `public_only`, every request the client sends (redirect hops and robots.txt
        # included) and everything a browser render loads must go to a public address.
        self._guard = (address_guard or PublicAddressGuard()) if public_only else None
        event_hooks = {"request": [self._check_request]} if self._guard else {}
        if transport is None and self._guard is not None:
            # Connections go only to the addresses just checked (no DNS rebinding).
            transport = pinned_transport(self._guard)
        self._client = httpx.AsyncClient(
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
            },
            timeout=timeout_seconds,
            # Followed by hand in `fetch`, so robots.txt is checked on every hop.
            follow_redirects=False,
            transport=transport,
            event_hooks=event_hooks,
        )
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._browser = browser
        # Renders in the browser service instead (PM_BROWSER_SERVICE_URL).
        self._remote_browser = remote_browser
        # Each browser page costs far more memory than a download, so fewer run at once.
        self._browser_semaphore = asyncio.Semaphore(max_browser_pages)
        self._min_host_interval = min_seconds_between_same_host
        self._max_attempts = max_attempts
        self._respect_robots_txt = respect_robots_txt
        self._sleep = sleep
        self._clock = clock
        self._host_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._host_last_request: dict[str, float] = {}
        # One per site: a slow robots.txt only holds up its own site.
        self._robots_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._robots: dict[str, _RobotsRules] = {}

    @classmethod
    def from_settings(cls, settings: Settings, **overrides: Any) -> PageFetcher:
        options: dict[str, Any] = {
            "user_agent": settings.user_agent,
            "timeout_seconds": settings.request_timeout_seconds,
            "max_concurrency": settings.max_concurrent_requests,
            "min_seconds_between_same_host": settings.min_seconds_between_same_host,
            "max_attempts": settings.max_fetch_attempts,
            "respect_robots_txt": settings.respect_robots_txt,
            "max_browser_pages": settings.max_browser_pages,
            "public_only": not settings.allow_private_addresses,
        }
        if settings.browser_fallback and settings.browser_service_url:
            options["remote_browser"] = RemoteBrowser(
                settings.browser_service_url, timeout_seconds=settings.browser_timeout_seconds
            )
        elif settings.browser_fallback and playwright_installed():
            options["browser"] = BrowserRenderer(
                user_agent=settings.user_agent,
                timeout_seconds=settings.browser_timeout_seconds,
                sandbox=settings.browser_sandbox,
            )
        return cls(**(options | overrides))

    async def __aenter__(self) -> PageFetcher:
        return self

    async def __aexit__(self, *_exc_info) -> None:
        await self.aclose()

    @property
    def can_render(self) -> bool:
        return self._browser is not None or self._remote_browser is not None

    async def aclose(self) -> None:
        await self._client.aclose()
        if self._browser is not None:
            await self._browser.aclose()
        if self._remote_browser is not None:
            await self._remote_browser.aclose()

    async def fetch(self, url: str) -> str:
        await self._check_robots(url)
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            page = await self._get_with_retries(current)
            if page.next_url is None:
                return page.text
            try:
                await self._check_robots(page.next_url)
            except FetchError as exc:
                raise FetchError(f"{exc} (redirected from {url})") from None
            current = page.next_url
        raise FetchError(f"Too many redirects from {url}")

    async def render(self, url: str, *, wait_for: str | None = None) -> str:
        """HTML after running the page's scripts. Same robots.txt and per-host spacing as
        `fetch`; one attempt only, since a browser render is expensive."""
        if self._remote_browser is not None:
            return await self._render_in_service(self._remote_browser, url, wait_for)
        if self._browser is None:
            raise FetchError(
                f"Browser rendering is not available here; install it with: {INSTALL_HINT}"
            )
        await self._check_robots(url)
        # The store's turn first, as in `fetch`: a busy store holds no browser page meanwhile.
        await self._wait_for_host_slot(url)
        async with self._browser_semaphore:
            return await self._browser.render(
                url,
                wait_for=wait_for,
                check_navigation=self._check_robots,
                check_request=self._guard.check_url if self._guard else None,
                # The browser's own connections would skip the pinned addresses.
                forward_with=self._client if self._guard else None,
            )

    async def _render_in_service(
        self, service: RemoteBrowser, url: str, wait_for: str | None
    ) -> str:
        """`render` in the browser service, which checks each request the page makes."""
        await self._check_robots(url)
        if self._guard is not None:
            # The service checks it too; a private address is never even sent there.
            await self._guard.check_url(url)
        # The service paces each store for everyone it renders for.
        async with self._browser_semaphore:
            return await service.render(url, wait_for=wait_for)

    async def _check_request(self, request: httpx.Request) -> None:
        if self._guard is not None:
            await self._guard.check_url(str(request.url))

    async def _get_with_retries(self, url: str) -> _Page:
        """A successful or redirect response; errors are retried when they may be temporary."""
        last_error = "no attempt made"
        for attempt in range(1, self._max_attempts + 1):
            # The store's turn is waited for before taking a download slot, so a busy store
            # does not keep the others waiting; backoff sleeps hold no slot either.
            await self._wait_for_host_slot(url)
            retry_after: float | None = None
            try:
                async with self._semaphore:
                    response = await self._get(url)
            except httpx.TransportError as exc:
                if _is_dns_failure(exc):
                    # The store's name does not resolve: a typo or a dead site, not a hiccup.
                    host = httpx.URL(url).host
                    raise FetchError(
                        f"Could not find the server {host} (DNS lookup failed)"
                    ) from None
                last_error = type(exc).__name__
            else:
                if response.is_success or response.next_url is not None:
                    return response
                if response.status_code not in _RETRYABLE_STATUS:
                    raise FetchError(f"HTTP {response.status_code} for {url}")
                last_error = f"HTTP {response.status_code}"
                retry_after = _parse_retry_after(response.retry_after)

            if attempt < self._max_attempts:
                delay = retry_after if retry_after is not None else 2.0**attempt
                logger.debug("Retrying %s in %.1fs after %s", url, delay, last_error)
                await self._sleep(delay)
        raise FetchError(f"Gave up on {url} after {self._max_attempts} attempts ({last_error})")

    async def _get(self, url: str) -> _Page:
        response = await self._client.send(self._client.build_request("GET", url), stream=True)
        try:
            body = await read_capped(response, url)
        finally:
            await response.aclose()
        next_request = response.next_request
        return _Page(
            status_code=response.status_code,
            text=body.decode(response.encoding or "utf-8", errors="replace"),
            next_url=str(next_request.url) if next_request is not None else None,
            retry_after=response.headers.get("Retry-After"),
        )

    async def _wait_for_host_slot(self, url: str) -> None:
        # Requests to the same store are spaced out; different stores still run in parallel.
        host = httpx.URL(url).host
        async with self._host_locks[host]:
            elapsed = self._clock() - self._host_last_request.get(host, -math.inf)
            if elapsed < self._min_host_interval:
                await self._sleep(self._min_host_interval - elapsed)
            self._host_last_request[host] = self._clock()

    async def _check_robots(self, url: str) -> None:
        """Raises FetchError when robots.txt does not allow `url`."""
        if not self._respect_robots_txt:
            return
        parsed = httpx.URL(url)
        origin = f"{parsed.scheme}://{parsed.netloc.decode()}"
        async with self._robots_locks[origin]:
            rules = self._robots.get(origin)
            if rules is None or rules.expires_at <= self._clock():
                rules = self._robots[origin] = await self._load_robots(origin)
        rules.check(url, origin)

    async def _load_robots(self, origin: str) -> _RobotsRules:
        now = self._clock()
        try:
            # Redirects are allowed here: many sites send robots.txt to their main domain.
            async with self._client.stream(
                "GET", f"{origin}/robots.txt", follow_redirects=True
            ) as response:
                body = await _read_head(response, ROBOTS_MAX_BYTES) if response.is_success else b""
        except httpx.HTTPError as exc:
            return self._unreachable_robots(origin, type(exc).__name__, now)
        if response.is_success:
            parser = RobotFileParser()
            parser.parse(body.decode(response.encoding or "utf-8", errors="replace").splitlines())
            return _RobotsRules(now + ROBOTS_CACHE_SECONDS, parser=parser)
        if response.status_code == 429 or response.status_code >= 500:
            return self._unreachable_robots(origin, f"HTTP {response.status_code}", now)
        # 4xx: the site published no rules, so everything is allowed.
        return _RobotsRules(now + ROBOTS_CACHE_SECONDS)

    @staticmethod
    def _unreachable_robots(origin: str, reason: str, now: float) -> _RobotsRules:
        logger.warning("robots.txt of %s could not be read (%s); will try again", origin, reason)
        return _RobotsRules(now + ROBOTS_RETRY_SECONDS, unreachable=reason)


@dataclass(frozen=True)
class _Page:
    status_code: int
    text: str
    next_url: str | None  # where a redirect points
    retry_after: str | None

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300


async def _read_head(response: httpx.Response, limit: int) -> bytes:
    """At most the first `limit` bytes of a streamed response; the rest is never downloaded."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        chunks.append(chunk[: limit - size])
        size += len(chunks[-1])
        if size >= limit:
            break
    return b"".join(chunks)


def _is_dns_failure(exc: BaseException) -> bool:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, socket.gaierror):
            return True
        cause = cause.__cause__ or cause.__context__
    return False


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None  # HTTP-date form; the default backoff is good enough
    return min(max(seconds, 0.0), _MAX_RETRY_AFTER_SECONDS)
