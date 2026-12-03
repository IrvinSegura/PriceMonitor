"""Headless Chromium for pages that build their price with JavaScript.

Optional: needs `pip install -e ".[browser]"` and `python -m playwright install chromium`.
The browser starts on the first page that needs it, so rounds where every store publishes
its price in the HTML never launch it.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import httpx

from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.responses import read_capped

if TYPE_CHECKING:
    from playwright.async_api import (
        Browser,
        BrowserContext,
        Page,
        Playwright,
        Request,
        Route,
        WebSocketRoute,
    )

logger = logging.getLogger(__name__)

INSTALL_HINT = 'python -m pip install -e ".[browser]" && python -m playwright install chromium'
# Prices never depend on these, and skipping them makes a render several times cheaper.
_BLOCKED_RESOURCES = frozenset({"image", "media", "font"})
# After the DOM is ready, how long to wait for the network to go quiet (XHR price calls).
_MAX_SETTLE_SECONDS = 10.0
# Headers that describe one connection or encoding, not the content handed to the browser.
_HOP_BY_HOP = frozenset(
    {"connection", "content-encoding", "content-length", "host", "keep-alive", "transfer-encoding"}
)
# WebRTC could otherwise reach addresses on the local network without any HTTP request.
_LAUNCH_ARGS = ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]


def playwright_installed() -> bool:
    return importlib.util.find_spec("playwright") is not None


class BrowserRenderer:
    def __init__(self, *, user_agent: str, timeout_seconds: float, sandbox: bool = True) -> None:
        self._user_agent = user_agent
        self._sandbox = sandbox
        self._timeout_ms = timeout_seconds * 1000
        self._start_lock = asyncio.Lock()
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        # The browser's start while it runs, and the renders cancelled mid-way whose new
        # context is still to be closed (kept here so the tasks are not garbage-collected).
        self._starting: asyncio.Future[Browser] | None = None
        self._closing_late: set[asyncio.Task[None]] = set()

    async def render(
        self,
        url: str,
        *,
        wait_for: str | None = None,
        check_navigation: Callable[[str], Awaitable[None]] | None = None,
        check_request: Callable[[str], Awaitable[None]] | None = None,
        forward_with: httpx.AsyncClient | None = None,
    ) -> str:
        """HTML of the page after its scripts ran. With `wait_for`, waits for that CSS
        selector to appear; otherwise until the network is idle (at most a few seconds).

        `check_navigation` raises FetchError for a URL the page must not go to (robots.txt):
        navigations the page starts itself are blocked before the request; for HTTP
        redirects, which the browser follows on its own, the final URL is checked and its
        content discarded.

        `check_request` raises FetchError for any URL the page must not load at all (private
        addresses): such a navigation fails the render, any other request is just dropped.

        With `forward_with`, the browser connects to nothing itself: every request it makes is
        sent by that client (whose connections only go to checked addresses) and its answer
        handed back. WebSockets are refused, since they cannot be forwarded."""
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError

        browser = await self._ensure_browser()
        # A fresh context per page: no cookies or storage leak from one store to another.
        creating = asyncio.ensure_future(
            browser.new_context(
                user_agent=self._user_agent,
                locale="es-MX",
                accept_downloads=False,
                service_workers="block",
            )
        )
        try:
            # Shielded: if the render is cancelled now, Chromium still makes the context, and
            # it is closed once it exists instead of staying open for good.
            context = await asyncio.shield(creating)
        except asyncio.CancelledError:
            closing = asyncio.create_task(_close_when_made(creating))
            self._closing_late.add(closing)
            closing.add_done_callback(self._closing_late.discard)
            raise
        except PlaywrightError as exc:
            raise FetchError(f"The browser failed: {_first_line(exc)}") from exc
        try:
            page = await context.new_page()
            blocked: list[FetchError] = []
            if forward_with is not None:
                await context.route_web_socket("**/*", _refuse_web_socket)
            # On the whole context, not the page: a pop-up the page opens gets the same checks.
            await context.route(
                "**/*",
                _router(page, url, check_navigation, check_request, blocked, forward_with),
            )
            context.on("page", _close_pop_up)
            try:
                response = await page.goto(
                    url, wait_until="domcontentloaded", timeout=self._timeout_ms
                )
            except PlaywrightTimeoutError as exc:
                raise FetchError(f"Browser timed out loading {url}") from exc
            except PlaywrightError as exc:
                if blocked:
                    raise blocked[0] from None
                raise FetchError(f"Browser could not load {url}: {_first_line(exc)}") from exc
            if blocked:
                raise blocked[0]
            # `response.url` is where HTTP redirects ended; `page.url` may already be an error
            # page if a script navigated away and was blocked.
            if check_navigation is not None and response is not None and response.url != url:
                await check_navigation(response.url)
            if response is not None and not response.ok:
                raise FetchError(f"HTTP {response.status} for {url} (browser)")
            try:
                if wait_for:
                    await page.wait_for_selector(wait_for, timeout=self._timeout_ms)
                else:
                    await page.wait_for_load_state(
                        "networkidle", timeout=min(self._timeout_ms, _MAX_SETTLE_SECONDS * 1000)
                    )
            except PlaywrightTimeoutError:
                # Pages with analytics or polling never go idle; take what has rendered.
                # A selector that never shows up is reported by the extractor.
                pass
            except PlaywrightError as exc:
                # An invalid selector; the extractor explains it better.
                logger.debug("Waiting on %s failed: %s", url, _first_line(exc))
            if blocked:
                raise blocked[0]
            return await page.content()
        except PlaywrightTimeoutError as exc:
            raise FetchError(f"Browser timed out on {url}") from exc
        except PlaywrightError as exc:
            # The browser died mid-render (out of memory, say); the next render starts another.
            raise FetchError(f"The browser failed on {url}: {_first_line(exc)}") from exc
        finally:
            with contextlib.suppress(PlaywrightError):
                await context.close()

    async def _aclose_quietly(self) -> None:
        from playwright.async_api import Error as PlaywrightError

        with contextlib.suppress(PlaywrightError):
            await self.aclose()
        self._browser = None
        self._playwright = None

    async def aclose(self) -> None:
        starting, self._starting = self._starting, None
        if starting is not None:
            # A start no render waits for any more: close what it started too.
            with contextlib.suppress(FetchError):
                self._browser = await starting
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

    async def _ensure_browser(self) -> Browser:
        async with self._start_lock:
            if self._browser is not None and not self._browser.is_connected():
                logger.warning("The browser stopped; starting it again")
                await self._aclose_quietly()
            if self._browser is None:
                if self._starting is None:
                    self._starting = asyncio.ensure_future(self._start())
                starting = self._starting
                try:
                    # Shielded: a render cancelled meanwhile (its client left) leaves the start
                    # to the next render, instead of a Chromium that nobody would ever close.
                    self._browser = await asyncio.shield(starting)
                finally:
                    if starting.done():
                        self._starting = None
            return self._browser

    async def _start(self) -> Browser:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import async_playwright

        playwright = await async_playwright().start()
        try:
            # Playwright turns Chromium's sandbox off unless asked for it.
            browser = await playwright.chromium.launch(
                headless=True, args=_LAUNCH_ARGS, chromium_sandbox=self._sandbox
            )
        except PlaywrightError as exc:
            await playwright.stop()
            if self._sandbox and "sandbox" in str(exc).casefold():
                # Root, or a container whose seccomp profile blocks the sandbox.
                raise FetchError(
                    f"Could not start the browser ({_first_line(exc)}). Its sandbox "
                    "is not available here: allow it (in Docker, with the seccomp "
                    "profile in deploy/chrome-seccomp.json, as compose.yaml does)"
                ) from exc
            raise FetchError(
                f"Could not start the browser ({_first_line(exc)}). Install it with: {INSTALL_HINT}"
            ) from exc
        except BaseException:
            await playwright.stop()
            raise
        self._playwright = playwright
        logger.debug("Started headless Chromium")
        return browser


async def _close_when_made(creating: asyncio.Future[BrowserContext]) -> None:
    """Closes the context of a cancelled render once Chromium has made it."""
    from playwright.async_api import Error as PlaywrightError

    with contextlib.suppress(PlaywrightError):
        context = await creating
        await context.close()


def _router(
    page: Page,
    first_url: str,
    check_navigation: Callable[[str], Awaitable[None]] | None,
    check_request: Callable[[str], Awaitable[None]] | None,
    blocked: list[FetchError],
    forward_with: httpx.AsyncClient | None = None,
) -> Callable[[Route], Awaitable[None]]:
    async def route(route: Route) -> None:
        request = route.request
        if request.resource_type in _BLOCKED_RESOURCES:
            await route.abort()
            return
        if check_request is not None and request.url.startswith(("http://", "https://")):
            try:
                await check_request(request.url)
            except FetchError as exc:
                # A script, frame or fetch() aimed at the local network: never sent.
                if _is_main_navigation(page, request):
                    blocked.append(exc)
                await route.abort("blockedbyclient")
                return
        if check_navigation is not None and _is_new_navigation(page, request, first_url):
            try:
                await check_navigation(request.url)
            except FetchError as exc:
                blocked.append(exc)
                await route.abort("blockedbyclient")
                return
        if forward_with is not None:
            if not request.url.startswith(("http://", "https://")):
                await route.continue_()  # data: and blob: URLs never leave the browser
                return
            try:
                await _forward(forward_with, route)
            except FetchError as exc:
                if _is_main_navigation(page, request):
                    blocked.append(exc)
                await route.abort("blockedbyclient")
            return
        await route.continue_()

    return route


async def _forward(client: httpx.AsyncClient, route: Route) -> None:
    """Sends the browser's request with `client` and hands the answer back to the browser."""
    request = route.request
    headers = {
        name: value
        for name, value in (await request.all_headers()).items()
        if not name.startswith(":") and name.lower() not in _HOP_BY_HOP
    }
    try:
        response = await client.send(
            client.build_request(
                request.method, request.url, headers=headers, content=request.post_data_buffer
            ),
            stream=True,
            follow_redirects=False,  # the browser follows them, through here again
        )
        try:
            body = await read_capped(response, request.url)
        finally:
            await response.aclose()
    except httpx.HTTPError:
        await route.abort("failed")
        return
    answer: dict[str, str] = {}
    for name, value in response.headers.multi_items():
        if name.lower() in _HOP_BY_HOP:
            continue
        # Playwright takes repeated headers (Set-Cookie) joined by newlines.
        answer[name] = f"{answer[name]}\n{value}" if name in answer else value
    await route.fulfill(status=response.status_code, headers=answer, body=body)


async def _refuse_web_socket(web_socket: WebSocketRoute) -> None:
    await web_socket.close(code=1008, reason="WebSockets are not allowed")


async def _close_pop_up(pop_up: Page) -> None:
    # Only the product page is read; windows it opens are never needed.
    from playwright.async_api import Error as PlaywrightError

    with contextlib.suppress(PlaywrightError):
        await pop_up.close()


def _is_new_navigation(page: Page, request: Request, first_url: str) -> bool:
    # The first URL was already checked; frames other than the main one are ads and widgets.
    return _is_main_navigation(page, request) and request.url != first_url


def _is_main_navigation(page: Page, request: Request) -> bool:
    if not request.is_navigation_request():
        return False
    from playwright.async_api import Error as PlaywrightError

    try:
        return request.frame == page.main_frame
    except PlaywrightError:
        # A pop-up's first navigation comes before its frame exists: it is not the page's.
        return False


def _first_line(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
