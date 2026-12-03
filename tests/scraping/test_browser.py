"""Browser fallback: when it is used, when it is not, and a real headless Chromium run
against a local page that builds its price with JavaScript (skipped without Chromium)."""

import asyncio
import socket
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from fakes import FakePageSource, product_page
from price_monitor.config import Settings
from price_monitor.scraping.addresses import PublicAddressGuard
from price_monitor.scraping.browser import BrowserRenderer, playwright_installed
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.extractors import PriceNotFoundError
from price_monitor.scraping.fetcher import PageFetcher
from price_monitor.scraping.scraper import scrape

URL = "https://store.example/p/1"
EMPTY_SHELL = "<html><body><div id='app'>Loading...</div></body></html>"


# When the browser is used


async def test_price_in_html_never_starts_the_browser() -> None:
    source = FakePageSource({URL: product_page("100")}, rendered={URL: product_page("999")})

    result = await scrape(source, URL, None)

    assert (result.extracted.price, result.rendered) == (Decimal("100.00"), False)
    assert source.calls == [("fetch", None)]


async def test_falls_back_to_the_browser_when_the_html_has_no_price() -> None:
    source = FakePageSource({URL: EMPTY_SHELL}, rendered={URL: '<span class="p">$1,299.00</span>'})

    result = await scrape(source, URL, "span.p")

    assert (result.extracted.price, result.rendered) == (Decimal("1299.00"), True)
    # The selector is passed on so the browser waits for that element to appear.
    assert source.calls == [("fetch", None), ("render", "span.p")]


async def test_products_known_to_need_the_browser_skip_the_download() -> None:
    source = FakePageSource(
        {URL: AssertionError("must not download")}, rendered={URL: product_page("100")}
    )

    result = await scrape(source, URL, None, needs_browser=True)

    assert result.rendered and source.calls == [("render", None)]


async def test_http_errors_are_not_retried_in_the_browser() -> None:
    # A store that answers 403 is blocking the monitor; a browser must not be used to get around it.
    source = FakePageSource(
        {URL: FetchError("HTTP 403 for " + URL)}, rendered={URL: product_page("100")}
    )

    with pytest.raises(FetchError, match="403"):
        await scrape(source, URL, None)
    assert source.calls == [("fetch", None)]


async def test_reports_when_even_the_rendered_page_has_no_price() -> None:
    source = FakePageSource({URL: EMPTY_SHELL}, rendered={URL: EMPTY_SHELL})

    with pytest.raises(PriceNotFoundError, match="also after rendering"):
        await scrape(source, URL, None)


async def test_without_a_browser_the_error_says_how_to_get_one() -> None:
    with pytest.raises(PriceNotFoundError, match="playwright install chromium"):
        await scrape(FakePageSource({URL: EMPTY_SHELL}), URL, None)
    with pytest.raises(FetchError, match="needs a browser"):
        await scrape(FakePageSource({URL: EMPTY_SHELL}), URL, None, needs_browser=True)


# The fetcher applies the same manners to the browser


class RecordingRenderer:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def render(self, url: str, *, wait_for: str | None = None, check_navigation=None) -> str:
        self.urls.append(url)
        return "<html>rendered</html>"

    async def aclose(self) -> None:
        pass


def make_fetcher(handler, **overrides) -> PageFetcher:
    options = {
        "user_agent": "test-agent",
        "timeout_seconds": 5,
        "max_concurrency": 2,
        "min_seconds_between_same_host": 0,
        "max_attempts": 1,
        "respect_robots_txt": True,
        "transport": httpx.MockTransport(handler),
    }
    return PageFetcher(**(options | overrides))


async def test_browser_render_respects_robots_txt() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="User-agent: *\nDisallow: /p/\n")

    renderer = RecordingRenderer()
    async with make_fetcher(handler, browser=renderer) as fetcher:
        with pytest.raises(FetchError, match=r"robots\.txt"):
            await fetcher.render(URL)
    assert renderer.urls == []


async def test_fetcher_without_browser_cannot_render() -> None:
    async with make_fetcher(lambda request: httpx.Response(404)) as fetcher:
        assert not fetcher.can_render
        with pytest.raises(FetchError, match="not available"):
            await fetcher.render(URL)


def test_browser_can_be_turned_off() -> None:
    fetcher = PageFetcher.from_settings(Settings(browser_fallback=False))
    assert not fetcher.can_render
    asyncio.run(fetcher.aclose())


# Real headless Chromium

_JS_PAGE = """<!doctype html>
<html><head><title>JS store</title></head>
<body><h1>Gaming laptop</h1><div id="app">Loading...</div>
<script>
  // The price arrives late, like an XHR call would bring it.
  setTimeout(() => {
    document.getElementById("app").innerHTML = '<span class="price">$24,999.00</span>';
  }, 300);
</script></body></html>"""


_JS_REDIRECT = "<html><body><script>location.href = '/private';</script></body></html>"

_XHR_PAGE = """<!doctype html>
<html><head><title>XHR store</title></head>
<body><h1>Monitor</h1><div id="app">Loading...</div>
<script>
  fetch("/price.json").then(r => r.json()).then(data => {
    document.getElementById("app").innerHTML = '<span class="price">' + data.price + '</span>';
  });
</script></body></html>"""


class _StoreHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        headers = {}
        if self.path == "/product":
            body, status = _JS_PAGE.encode(), 200
        elif self.path == "/robots.txt":
            body, status = b"User-agent: *\nDisallow: /private\n", 200
        elif self.path == "/js-redirect":
            body, status = _JS_REDIRECT.encode(), 200
        elif self.path == "/moved":
            body, status, headers = b"", 302, {"Location": "/private"}
        elif self.path == "/private":
            body, status = _JS_PAGE.encode(), 200
        elif self.path == "/xhr-product":
            body, status = _XHR_PAGE.encode(), 200
        elif self.path == "/price.json":
            body, status = b'{"price": "$1,234.50"}', 200
        else:
            body, status = b"not found", 404
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture(scope="module")
def js_store_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StoreHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/product"  # the others share its host
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def chromium_available() -> None:
    if not playwright_installed():
        pytest.skip("playwright is not installed")

    async def try_launch() -> str | None:
        renderer = BrowserRenderer(user_agent="test", timeout_seconds=10)
        try:
            await renderer._ensure_browser()
        except FetchError as exc:
            return str(exc)
        finally:
            await renderer.aclose()
        return None

    error = asyncio.run(try_launch())
    if error:
        pytest.skip(error)


async def test_real_browser_reads_a_price_built_with_javascript(
    chromium_available, js_store_url
) -> None:
    # The test server is on 127.0.0.1, which the address guard refuses by default.
    settings = Settings(
        min_seconds_between_same_host=0, request_timeout_seconds=10, allow_private_addresses=True
    )
    # The downloaded HTML only has "Loading...".
    async with PageFetcher.from_settings(settings, browser=None) as download_only:
        with pytest.raises(PriceNotFoundError):
            await scrape(download_only, js_store_url, "span.price")

    async with PageFetcher.from_settings(settings) as fetcher:
        assert fetcher.can_render
        result = await scrape(fetcher, js_store_url, "span.price")

    assert result.rendered
    assert result.extracted.price == Decimal("24999.00")
    assert result.extracted.title == "Gaming laptop"


@pytest.mark.parametrize("path", ["/js-redirect", "/moved"])
async def test_real_browser_is_not_led_where_robots_txt_forbids(
    chromium_available, js_store_url, path
) -> None:
    # The test server is on 127.0.0.1, which the address guard refuses by default.
    settings = Settings(
        min_seconds_between_same_host=0, request_timeout_seconds=10, allow_private_addresses=True
    )
    async with PageFetcher.from_settings(settings) as fetcher:
        with pytest.raises(FetchError, match=r"robots\.txt disallows .*/private"):
            await fetcher.render(js_store_url.replace("/product", path))


async def test_the_photo_comes_back_as_a_full_address() -> None:
    source = FakePageSource({URL: product_page("100", image="/img/1.jpg")})

    result = await scrape(source, URL, None)

    assert result.extracted.image == "https://store.example/img/1.jpg"


def _forwarding_fetcher() -> PageFetcher:
    """With the address guard on, so the browser's requests go through the fetcher's
    pinned connections; the guard lets 127.0.0.1 through, where the test store is."""
    return PageFetcher(
        user_agent="test-agent",
        timeout_seconds=10,
        max_concurrency=2,
        min_seconds_between_same_host=0,
        max_attempts=1,
        respect_robots_txt=True,
        browser=BrowserRenderer(user_agent="test-agent", timeout_seconds=10),
        public_only=True,
        address_guard=PublicAddressGuard(allow=lambda address: address == "127.0.0.1"),
    )


async def test_real_browser_requests_go_through_the_guarded_connections(
    chromium_available, js_store_url
) -> None:
    async with _forwarding_fetcher() as fetcher:
        result = await scrape(
            fetcher, js_store_url.replace("/product", "/xhr-product"), "span.price"
        )
        with pytest.raises(FetchError, match=r"robots\.txt disallows .*/private"):
            await fetcher.render(js_store_url.replace("/product", "/moved"))

    assert result.rendered
    assert result.extracted.price == Decimal("1234.50")


async def test_real_browser_cannot_reach_a_refused_address(
    chromium_available, js_store_url
) -> None:
    fetcher = PageFetcher(
        user_agent="test-agent",
        timeout_seconds=10,
        max_concurrency=2,
        min_seconds_between_same_host=0,
        max_attempts=1,
        respect_robots_txt=False,
        browser=BrowserRenderer(user_agent="test-agent", timeout_seconds=10),
        public_only=True,  # 127.0.0.1 is not public
    )
    async with fetcher:
        with pytest.raises(FetchError, match="private or local address"):
            await fetcher.render(js_store_url)


class _CountingHandler(BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self) -> None:
        type(self).hits += 1
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_args) -> None:
        pass


class _IPv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _pop_up_handler(target: str) -> type[BaseHTTPRequestHandler]:
    page = (
        "<html><body><span class='price'>$10.00</span>"
        f"<script>window.open({target!r});</script></body></html>"
    ).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body, status = (page, 200) if self.path == "/product" else (b"", 404)
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args) -> None:
            pass

    return Handler


async def test_real_browser_pop_ups_cannot_reach_a_refused_address(chromium_available) -> None:
    # The refused address is ::1, where a second server counts what reaches it.
    try:
        secret = _IPv6Server(("::1", 0), _CountingHandler)
    except OSError:
        pytest.skip("no IPv6 loopback")
    store = ThreadingHTTPServer(
        ("127.0.0.1", 0), _pop_up_handler(f"http://[::1]:{secret.server_address[1]}/secret")
    )
    for server in (secret, store):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    _CountingHandler.hits = 0
    try:
        async with _forwarding_fetcher() as fetcher:
            html = await fetcher.render(f"http://127.0.0.1:{store.server_address[1]}/product")
    finally:
        for server in (secret, store):
            server.shutdown()
            server.server_close()

    assert "$10.00" in html
    assert _CountingHandler.hits == 0


# Chromium's sandbox (PM_BROWSER_SANDBOX)


def test_the_sandbox_is_on_unless_turned_off(monkeypatch) -> None:
    assert Settings(_env_file=None).browser_sandbox is True
    monkeypatch.setenv("PM_BROWSER_SANDBOX", "false")
    assert Settings(_env_file=None).browser_sandbox is False


class _FakeChromium:
    def __init__(self) -> None:
        self.launches: list[dict] = []

    async def launch(self, **options):
        self.launches.append(options)
        return object()


class _FakePlaywright:
    def __init__(self, chromium: _FakeChromium) -> None:
        self.chromium = chromium

    async def stop(self) -> None:
        pass


class _FakeBrowser:
    def __init__(self, new_context=None) -> None:
        self.closed = False
        self._new_context = new_context

    def is_connected(self) -> bool:
        return True

    async def new_context(self, **_options):
        return await self._new_context()

    async def close(self) -> None:
        self.closed = True


async def test_a_render_cancelled_while_chromium_starts_leaves_it_to_the_next(
    monkeypatch,
) -> None:
    pytest.importorskip("playwright")
    import playwright.async_api

    launching, go_on = asyncio.Event(), asyncio.Event()
    launched: list[_FakeBrowser] = []
    stopped: list[bool] = []

    class Chromium:
        async def launch(self, **_options):
            launching.set()
            await go_on.wait()
            launched.append(_FakeBrowser())
            return launched[-1]

    class Driver:
        chromium = Chromium()

        async def stop(self) -> None:
            stopped.append(True)

    class Starter:
        async def start(self):
            return Driver()

    monkeypatch.setattr(playwright.async_api, "async_playwright", Starter)
    renderer = BrowserRenderer(user_agent="test", timeout_seconds=5)

    first = asyncio.create_task(renderer._ensure_browser())
    await asyncio.wait_for(launching.wait(), 1)
    first.cancel()  # its client left
    with pytest.raises(asyncio.CancelledError):
        await first
    go_on.set()
    browser = await asyncio.wait_for(renderer._ensure_browser(), 1)
    await renderer.aclose()

    assert launched == [browser]  # one Chromium, used by the next render
    assert browser.closed and stopped == [True]


async def test_a_render_cancelled_while_its_context_is_made_closes_it() -> None:
    pytest.importorskip("playwright")
    making, go_on = asyncio.Event(), asyncio.Event()

    class Context:
        closed = False

        async def close(self) -> None:
            Context.closed = True

    async def new_context() -> Context:
        making.set()
        await go_on.wait()
        return Context()

    renderer = BrowserRenderer(user_agent="test", timeout_seconds=5)
    renderer._browser = _FakeBrowser(new_context)  # type: ignore[assignment]

    render = asyncio.create_task(renderer.render("https://store.example/p/1"))
    await asyncio.wait_for(making.wait(), 1)
    render.cancel()
    with pytest.raises(asyncio.CancelledError):
        await render
    go_on.set()
    await asyncio.wait_for(asyncio.gather(*renderer._closing_late), 1)

    assert Context.closed


@pytest.mark.parametrize("sandbox", [True, False])
async def test_the_sandbox_setting_reaches_chromium(monkeypatch, sandbox) -> None:
    pytest.importorskip("playwright")
    import playwright.async_api

    chromium = _FakeChromium()

    class _Starter:
        async def start(self):
            return _FakePlaywright(chromium)

    monkeypatch.setattr(playwright.async_api, "async_playwright", _Starter)
    monkeypatch.setattr("price_monitor.scraping.fetcher.playwright_installed", lambda: True)
    settings = Settings(_env_file=None, browser_sandbox=sandbox)
    fetcher = PageFetcher.from_settings(settings)

    await fetcher._browser._ensure_browser()

    [options] = chromium.launches
    assert options["chromium_sandbox"] is sandbox
