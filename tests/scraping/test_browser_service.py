"""The browser service and the monitor's client for it: pages rendered in another process."""

import asyncio
import json
import ssl
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from price_monitor.config import Settings
from price_monitor.scraping.addresses import PublicAddressGuard
from price_monitor.scraping.browser_service import create_browser_app
from price_monitor.scraping.errors import BrowserBusyError, FetchError
from price_monitor.scraping.fetcher import MAX_RESPONSE_BYTES, PageFetcher
from price_monitor.scraping.remote_browser import RemoteBrowser

PRODUCT_URL = "https://store.example/p/1"
SERVICE = "https://browser:8502"
# What a client of a service without a token names as its host.
LOCAL = "http://127.0.0.1:8502"
TOKEN = "s3cret-s3cret-s3cret"


class FakeRenderer:
    def __init__(self, html: str = "<html>rendered</html>", error: str | None = None) -> None:
        self.html = html
        self.error = error
        self.calls: list[tuple[str, str | None]] = []
        self.closed = False

    async def render(
        self, url: str, *, wait_for: str | None = None, queue_seconds: float | None = None
    ) -> str:
        self.calls.append((url, wait_for))
        if self.error is not None:
            raise FetchError(self.error)
        return self.html

    async def aclose(self) -> None:
        self.closed = True


# The service


def test_the_service_renders_a_page() -> None:
    renderer = FakeRenderer()
    with TestClient(create_browser_app(Settings(), renderer=renderer), base_url=LOCAL) as client:
        answer = client.post("/render", json={"url": PRODUCT_URL, "wait_for": ".price"})
        assert client.get("/health").text == "ok"

    assert answer.status_code == 200 and answer.text == "<html>rendered</html>"
    assert renderer.calls == [(PRODUCT_URL, ".price")]
    assert renderer.closed  # its browser stops with it


def test_the_service_says_why_a_page_could_not_be_rendered() -> None:
    renderer = FakeRenderer(error="robots.txt disallows fetching it")
    with TestClient(create_browser_app(Settings(), renderer=renderer), base_url=LOCAL) as client:
        answer = client.post("/render", json={"url": PRODUCT_URL})

    assert answer.status_code == 422 and answer.text == "robots.txt disallows fetching it"


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"url": "file:///etc/passwd"}).encode(),
        json.dumps({"url": "https://store.example/" + "a" * 3000}).encode(),
        json.dumps({"url": PRODUCT_URL, "wait_for": 3}).encode(),
        json.dumps({"url": PRODUCT_URL, "wait_for": "x" * 9000}).encode(),
    ],
)
def test_the_service_renders_only_web_pages(body: bytes) -> None:
    renderer = FakeRenderer()
    with TestClient(create_browser_app(Settings(), renderer=renderer), base_url=LOCAL) as client:
        answer = client.post("/render", content=body, headers={"content-type": "application/json"})

    assert answer.status_code == 400
    assert renderer.calls == []


def test_the_service_takes_json_only() -> None:
    renderer = FakeRenderer()
    with TestClient(create_browser_app(Settings(), renderer=renderer), base_url=LOCAL) as client:
        # What a page in a browser can post without a CORS preflight.
        answer = client.post(
            "/render",
            content=json.dumps({"url": PRODUCT_URL}),
            headers={"content-type": "text/plain"},
        )

    assert answer.status_code == 415
    assert renderer.calls == []


class _BrowserPage:
    """A browser whose renders wait until `release` is set."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.started = asyncio.Event()  # a render holds the page
        self.urls: list[str] = []

    async def render(self, url: str, **_options) -> str:
        self.urls.append(url)
        self.started.set()
        await self.release.wait()
        return "<html>rendered</html>"

    async def aclose(self) -> None:
        pass


def _service_fetcher(browser: _BrowserPage, **overrides) -> PageFetcher:
    options = {
        "user_agent": "test",
        "timeout_seconds": 5,
        "max_concurrency": 2,
        "min_seconds_between_same_host": 0,
        "max_attempts": 1,
        "respect_robots_txt": False,
        "browser": browser,
        "max_browser_pages": 1,
    }
    return PageFetcher(**(options | overrides))


async def test_a_busy_service_says_so_instead_of_queueing_forever() -> None:
    browser = _BrowserPage()
    settings = Settings(max_browser_pages=1, browser_timeout_seconds=0.05)
    app = create_browser_app(settings, renderer=_service_fetcher(browser))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
        first = asyncio.create_task(client.post("/render", json={"url": PRODUCT_URL}))
        await asyncio.wait_for(browser.started.wait(), 1)  # it holds the only page
        busy = await client.post("/render", json={"url": PRODUCT_URL})
        browser.release.set()
        assert (await first).status_code == 200

    assert busy.status_code == 503 and busy.text == "The browser is busy; try again later"


async def test_a_store_whose_turn_is_far_off_is_answered_busy_in_time() -> None:
    browser = _BrowserPage()
    browser.release.set()
    store_turn = asyncio.Event()  # never set: the store's next turn does not come

    async def wait_for_turn(_seconds: float) -> None:
        await store_turn.wait()

    fetcher = _service_fetcher(browser, min_seconds_between_same_host=3600, sleep=wait_for_turn)
    settings = Settings(max_browser_pages=1, browser_timeout_seconds=0.05)
    app = create_browser_app(settings, renderer=fetcher)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
        assert (await client.post("/render", json={"url": PRODUCT_URL})).status_code == 200
        # Its store's turn would make it wait an hour: the deadline covers that wait too.
        late = await asyncio.wait_for(client.post("/render", json={"url": PRODUCT_URL}), 1)
        other = await client.post("/render", json={"url": "https://other.example/p/2"})

    assert late.status_code == 503
    assert other.status_code == 200  # nothing it waited for was left held


async def test_renders_that_give_up_leave_no_turn_reserved() -> None:
    now = 0.0
    never = asyncio.Event()

    async def sleep(_seconds: float) -> None:
        await never.wait()

    browser = _BrowserPage()
    browser.release.set()
    fetcher = _service_fetcher(
        browser, min_seconds_between_same_host=3, sleep=sleep, clock=lambda: now
    )
    await fetcher.render(PRODUCT_URL, queue_seconds=1)
    # The store's next turn is 3 s off, more than these renders wait: busy at once.
    for _ in range(3):
        with pytest.raises(BrowserBusyError):
            await asyncio.wait_for(fetcher.render(PRODUCT_URL, queue_seconds=1), 1)

    now = 3.0  # the turn has come, and none of them pushed it further back
    assert await fetcher.render(PRODUCT_URL, queue_seconds=1)


async def test_a_render_turned_away_leaves_the_page_free() -> None:
    browser = _BrowserPage()

    def robots(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="User-agent: *\nDisallow: /blocked/\n")

    fetcher = _service_fetcher(
        browser, respect_robots_txt=True, transport=httpx.MockTransport(robots)
    )
    # Room to download robots.txt: a slow CI runner takes more than a few milliseconds.
    with pytest.raises(FetchError, match=r"robots\.txt"):
        await fetcher.render("https://store.example/blocked/1", queue_seconds=1)
    holding = asyncio.create_task(fetcher.render(PRODUCT_URL, queue_seconds=1))
    await asyncio.wait_for(browser.started.wait(), 1)  # it holds the only page
    # Same store, so robots.txt is already known: only the page is waited for.
    with pytest.raises(BrowserBusyError):
        await fetcher.render("https://store.example/p/2", queue_seconds=0.01)
    browser.release.set()
    await holding

    # Neither the refused nor the timed-out render kept the only page.
    assert await fetcher.render("https://other.example/p/3", queue_seconds=1)
    assert browser.urls == [PRODUCT_URL, "https://other.example/p/3"]


async def test_a_render_that_fails_leaves_the_page_free() -> None:
    class Failing(_BrowserPage):
        async def render(self, url: str, **options) -> str:
            if not self.urls:
                self.urls.append(url)
                raise FetchError("The page crashed")
            return await super().render(url, **options)

    browser = Failing()
    browser.release.set()
    fetcher = _service_fetcher(browser)
    with pytest.raises(FetchError, match="crashed"):
        await fetcher.render(PRODUCT_URL, queue_seconds=0.01)

    assert await fetcher.render("https://other.example/p/2", queue_seconds=0.01)


async def test_renders_of_one_store_stay_spaced_however_long_they_wait_for_a_page() -> None:
    now = 0.0
    starts: list[tuple[str, float]] = []

    async def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    class Timed(_BrowserPage):
        async def render(self, url: str, **options) -> str:
            starts.append((url, now))
            return await super().render(url, **options)

    browser = Timed()
    fetcher = _service_fetcher(
        browser, min_seconds_between_same_host=3, sleep=sleep, clock=lambda: now
    )
    # Another store holds the only page while two renders of this store queue up.
    busy = asyncio.create_task(fetcher.render("https://other.example/p/9"))
    await asyncio.wait_for(browser.started.wait(), 1)  # it holds the only page
    first = asyncio.create_task(fetcher.render(PRODUCT_URL))
    second = asyncio.create_task(fetcher.render("https://store.example/p/2"))
    await asyncio.sleep(0.01)
    browser.release.set()
    await asyncio.gather(busy, first, second)

    store = [at for url, at in starts if "store.example" in url]
    assert len(store) == 2 and store[1] - store[0] >= 3


async def test_a_render_waiting_for_a_page_holds_up_no_download_of_its_store() -> None:
    def store(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>downloaded</html>")

    browser = _BrowserPage()
    fetcher = _service_fetcher(browser, transport=httpx.MockTransport(store))
    # Another store holds the only page; a render of this store waits for it.
    busy = asyncio.create_task(fetcher.render("https://other.example/p/9"))
    await asyncio.wait_for(browser.started.wait(), 1)  # it holds the only page
    waiting = asyncio.create_task(fetcher.render(PRODUCT_URL))
    await asyncio.sleep(0.01)

    # A download of the same store needs no page: it goes now.
    assert await asyncio.wait_for(fetcher.fetch(PRODUCT_URL), 1) == "<html>downloaded</html>"
    browser.release.set()
    await asyncio.gather(busy, waiting)


async def test_a_fetcher_can_have_a_render_wait_of_its_own() -> None:
    browser = _BrowserPage()
    fetcher = _service_fetcher(browser, render_wait_seconds=0.01)
    holding = asyncio.create_task(fetcher.render(PRODUCT_URL))
    await asyncio.wait_for(browser.started.wait(), 1)  # it holds the only page
    # As the dashboard's renders do: told busy instead of waiting as long as it takes.
    with pytest.raises(BrowserBusyError):
        await fetcher.render("https://other.example/p/2")
    browser.release.set()
    await holding


async def test_a_render_waiting_for_its_store_takes_no_page_from_another_store() -> None:
    browser = _BrowserPage()
    browser.release.set()
    store_turn = asyncio.Event()  # never set: the store's next turn does not come

    async def wait_for_turn(_seconds: float) -> None:
        await store_turn.wait()

    fetcher = _service_fetcher(browser, min_seconds_between_same_host=3600, sleep=wait_for_turn)
    app = create_browser_app(Settings(max_browser_pages=1), renderer=fetcher)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
        assert (await client.post("/render", json={"url": PRODUCT_URL})).status_code == 200
        # The same store again: it waits for the store's turn, holding no page.
        waiting = asyncio.create_task(client.post("/render", json={"url": PRODUCT_URL}))
        await asyncio.sleep(0.01)
        other = await asyncio.wait_for(
            client.post("/render", json={"url": "https://other.example/p/2"}), 1
        )
        waiting.cancel()

    assert other.status_code == 200
    assert browser.urls == [PRODUCT_URL, "https://other.example/p/2"]


def test_with_a_token_the_service_renders_only_for_who_has_it() -> None:
    renderer = FakeRenderer()
    settings = Settings(browser_service_token=TOKEN)
    with TestClient(create_browser_app(settings, renderer=renderer)) as client:
        missing = client.post("/render", json={"url": PRODUCT_URL})
        wrong = client.post(
            "/render", json={"url": PRODUCT_URL}, headers={"authorization": "Bearer nope"}
        )
        right = client.post(
            "/render", json={"url": PRODUCT_URL}, headers={"authorization": f"Bearer {TOKEN}"}
        )
        assert client.get("/health").text == "ok"  # Docker's health check has no token

    assert missing.status_code == wrong.status_code == 401
    assert right.status_code == 200
    assert renderer.calls == [(PRODUCT_URL, None)]


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("127.0.0.1:8502", 200),
        ("LOCALHOST:8502", 200),
        ("[::1]:8502", 200),
        ("browser-service", 421),  # a bare name anyone on the network can answer for
        ("rebound.example:8502", 421),  # a web page's own domain, pointed at 127.0.0.1
        ("", 421),
    ],
)
def test_without_a_token_the_service_answers_only_this_computer(host: str, status: int) -> None:
    with TestClient(create_browser_app(Settings(), renderer=FakeRenderer())) as client:
        answer = client.post("/render", json={"url": PRODUCT_URL}, headers={"host": host})

    assert answer.status_code == status


@pytest.mark.parametrize("token", ["short", "  " + "x" * 15 + "  "])
def test_a_short_token_is_refused(token: str) -> None:
    with pytest.raises(ValueError, match="at least 16"):
        Settings(browser_service_token=token)


def test_spaces_around_the_token_are_not_part_of_it() -> None:
    settings = Settings(browser_service_token=f"  {TOKEN}\n")
    assert settings.browser_service_token is not None
    assert settings.browser_service_token.get_secret_value() == TOKEN
    assert Settings(browser_service_token="   ").browser_service_token is None


async def test_a_render_stops_when_its_client_leaves() -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()

    class HangsOnce(FakeRenderer):
        async def render(self, url: str, *, wait_for: str | None = None, **_options) -> str:
            if not started.is_set():
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    stopped.set()
                    raise
            return await super().render(url, wait_for=wait_for)

    app = create_browser_app(Settings(max_browser_pages=1), renderer=HangsOnce())
    inbox: asyncio.Queue[dict] = asyncio.Queue()
    inbox.put_nowait({"type": "http.request", "body": b'{"url": "%s"}' % PRODUCT_URL.encode()})
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/render",
        "raw_path": b"/render",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json"), (b"host", b"127.0.0.1:8502")],
        "server": ("127.0.0.1", 8502),
        "client": ("monitor", 50000),
    }

    async def ignore(_message: dict) -> None:
        pass

    call = asyncio.create_task(app(scope, inbox.get, ignore))
    await asyncio.wait_for(started.wait(), 1)
    inbox.put_nowait({"type": "http.disconnect"})  # the monitor gave up on it
    await asyncio.wait_for(call, 1)

    assert stopped.is_set()
    # Its page is free again for the next render.
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
        answer = await client.post("/render", json={"url": PRODUCT_URL})
    assert answer.status_code == 200


# The client


def _remote(handler) -> RemoteBrowser:
    return RemoteBrowser(SERVICE, timeout_seconds=5, transport=httpx.MockTransport(handler))


async def test_the_client_sends_the_url_and_selector() -> None:
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{SERVICE}/render"
        sent.append(json.loads(request.content))
        return httpx.Response(200, text="<html>ok</html>")

    remote = _remote(handler)
    assert await remote.render(PRODUCT_URL, wait_for=".price") == "<html>ok</html>"
    await remote.aclose()
    assert sent == [{"url": PRODUCT_URL, "wait_for": ".price"}]


async def test_the_client_sends_the_token() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, text="<html>ok</html>")

    remote = RemoteBrowser(
        SERVICE, timeout_seconds=5, token=TOKEN, transport=httpx.MockTransport(handler)
    )
    await remote.render(PRODUCT_URL)
    await remote.aclose()
    assert seen == [f"Bearer {TOKEN}"]


async def test_the_client_reaches_a_unix_socket() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(str(request.url))
        return httpx.Response(200, text="<html>ok</html>")

    remote = RemoteBrowser(
        "unix:///run/browser/browser.sock",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    await remote.render(PRODUCT_URL)
    await remote.aclose()
    assert hosts == ["http://browser-service/render"]

    # Without a transport of its own, it builds one for the socket.
    default = RemoteBrowser("unix:///run/browser/browser.sock", timeout_seconds=5)
    pool = default._client._transport._pool  # type: ignore[attr-defined]
    assert pool._uds == "/run/browser/browser.sock"
    await default.aclose()


def test_the_service_address_must_be_one_the_client_knows() -> None:
    with pytest.raises(ValueError, match="PM_BROWSER_SERVICE_URL"):
        Settings(browser_service_url="browser:8502")
    # On another computer the token would cross the network in clear.
    with pytest.raises(ValueError, match="https://"):
        Settings(browser_service_url="http://browser:8502")
    # Names that only look like this computer's.
    for url in ("http://localhost.evil.example:8502", "http://127.0.0.1@evil.example:8502"):
        with pytest.raises(ValueError, match="https://"):
            Settings(browser_service_url=url)
    for url in (
        "http://127.0.0.1:8502",
        "http://[::1]:8502",
        "http://LOCALHOST:8502",
        SERVICE,
        "unix:///run/b.sock",
    ):
        assert Settings(browser_service_url=url).browser_service_url == url
    assert Settings(browser_service_url="").browser_service_url == ""
    assert Settings(browser_service_token="").browser_service_token is None


def test_the_service_ca_is_checked_with_the_settings(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no such file"):
        Settings(browser_service_url=SERVICE, browser_service_ca_file=str(tmp_path / "x.pem"))
    # Not used, so not checked: Docker Compose's containers reach the service by a socket
    # whatever .env names.
    missing = str(tmp_path / "x.pem")
    assert Settings(browser_service_url="unix:///run/b.sock", browser_service_ca_file=missing)
    assert Settings(browser_service_ca_file="").browser_service_ca_file == ""


async def test_only_the_client_trusts_the_service_ca(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ca = tmp_path / "service-ca.pem"
    ca.write_text("")
    trusted: list[str | None] = []
    real = ssl.create_default_context

    def remember(*args, cafile: str | None = None, **kwargs) -> ssl.SSLContext:
        trusted.append(cafile)
        return real(*args, **kwargs)

    monkeypatch.setattr(ssl, "create_default_context", remember)
    settings = Settings(browser_service_url=SERVICE, browser_service_ca_file=str(ca))
    fetcher = PageFetcher.from_settings(settings)
    await fetcher.aclose()

    # One context trusts it, the service client's; the store downloads keep the public CAs.
    assert trusted.count(str(ca)) == 1


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(401, text="Unauthorized"), "PM_BROWSER_SERVICE_TOKEN"),
        (httpx.Response(422, text="HTTP 404 for it (browser)"), "HTTP 404 for it"),
        (httpx.Response(500, text="Internal Server Error"), "answered HTTP 500"),
        (httpx.Response(503, text="Every browser page is busy"), "is busy"),
        (httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1)), "larger than"),
    ],
)
async def test_the_client_turns_failures_into_fetch_errors(answer, message) -> None:
    remote = _remote(lambda _request: answer)
    with pytest.raises(FetchError, match=message):
        await remote.render(PRODUCT_URL)
    await remote.aclose()


async def test_a_service_that_is_down_is_a_fetch_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    remote = _remote(handler)
    with pytest.raises(FetchError, match="could not be reached"):
        await remote.render(PRODUCT_URL)
    await remote.aclose()


async def test_a_service_that_takes_too_long_is_told_apart() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    remote = _remote(handler)
    with pytest.raises(FetchError, match="took too long"):
        await remote.render(PRODUCT_URL)
    await remote.aclose()


# The fetcher, rendering in the service


class FakeRemote:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.closed = False

    async def render(self, url: str, *, wait_for: str | None = None) -> str:
        self.calls.append(url)
        return "<html>from the service</html>"

    async def aclose(self) -> None:
        self.closed = True


async def _no_sleep(_seconds: float) -> None:
    return None


def _fetcher(remote, robots: str = "", **overrides) -> PageFetcher:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/robots.txt"
        return httpx.Response(200, text=robots) if robots else httpx.Response(404)

    options = {
        "user_agent": "test-agent",
        "timeout_seconds": 5,
        "max_concurrency": 2,
        "min_seconds_between_same_host": 0,
        "max_attempts": 1,
        "respect_robots_txt": True,
        "transport": httpx.MockTransport(handler),
        "sleep": _no_sleep,
        "remote_browser": remote,
    }
    return PageFetcher(**(options | overrides))


async def test_the_fetcher_renders_in_the_service() -> None:
    remote = FakeRemote()
    async with _fetcher(remote) as fetcher:
        assert fetcher.can_render
        assert await fetcher.render(PRODUCT_URL) == "<html>from the service</html>"
    assert remote.calls == [PRODUCT_URL]
    assert remote.closed


async def test_a_render_waiting_for_its_store_holds_none_of_the_monitors_pages() -> None:
    store_turn = asyncio.Event()  # never set: the store's next turn does not come

    async def wait_for_turn(_seconds: float) -> None:
        await store_turn.wait()

    remote = FakeRemote()
    fetcher = _fetcher(
        remote, max_browser_pages=1, min_seconds_between_same_host=3600, sleep=wait_for_turn
    )
    async with fetcher:
        await fetcher.render(PRODUCT_URL)
        # The same store again: it waits for its turn here, before asking the service.
        waiting = asyncio.create_task(fetcher.render(PRODUCT_URL))
        await asyncio.sleep(0.01)
        other = await asyncio.wait_for(fetcher.render("https://other.example/p/2"), 1)
        waiting.cancel()

    assert other == "<html>from the service</html>"
    assert remote.calls == [PRODUCT_URL, "https://other.example/p/2"]


async def test_a_render_with_the_service_is_answered_busy_in_time_too() -> None:
    release = asyncio.Event()
    started = asyncio.Event()

    class Slow(FakeRemote):
        async def render(self, url: str, *, wait_for: str | None = None) -> str:
            started.set()
            await release.wait()
            return await super().render(url, wait_for=wait_for)

    async with _fetcher(Slow(), max_browser_pages=1) as fetcher:
        holding = asyncio.create_task(fetcher.render(PRODUCT_URL))
        await asyncio.wait_for(started.wait(), 1)  # it holds the only page
        # Same store, so robots.txt is already known: only the page is waited for.
        with pytest.raises(BrowserBusyError):
            await fetcher.render("https://store.example/p/2", queue_seconds=0.01)
        release.set()
        await holding


async def test_a_robots_txt_slower_than_the_deadline_is_still_kept() -> None:
    loads = 0
    answer = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal loads
        loads += 1
        await answer.wait()
        return httpx.Response(404)

    remote = FakeRemote()
    async with _fetcher(remote, transport=httpx.MockTransport(handler)) as fetcher:
        for _ in range(2):
            with pytest.raises(BrowserBusyError):
                await fetcher.render(PRODUCT_URL, queue_seconds=0.01)
        answer.set()
        await asyncio.sleep(0.01)  # the load ends with nobody waiting for it
        assert await fetcher.render(PRODUCT_URL, queue_seconds=0.01)

    # One load, shared and kept: not started over by each render that gave up on it.
    assert loads == 1
    assert remote.calls == [PRODUCT_URL]


async def test_robots_txt_is_checked_before_asking_the_service() -> None:
    remote = FakeRemote()
    async with _fetcher(remote, robots="User-agent: *\nDisallow: /p/") as fetcher:
        with pytest.raises(FetchError, match=r"robots\.txt disallows"):
            await fetcher.render(PRODUCT_URL)
    assert remote.calls == []


async def test_a_private_address_is_never_sent_to_the_service() -> None:
    async def resolve(_host: str, _port: int) -> list[str]:
        return ["192.168.1.1"]

    remote = FakeRemote()
    fetcher = _fetcher(
        remote,
        respect_robots_txt=False,
        public_only=True,
        address_guard=PublicAddressGuard(resolve=resolve),
    )
    with pytest.raises(FetchError, match="private or local address"):
        await fetcher.render("https://router.example/")
    await fetcher.aclose()
    assert remote.calls == []


async def test_the_setting_sends_renders_to_the_service() -> None:
    fetcher = PageFetcher.from_settings(Settings(browser_service_url=SERVICE))
    assert fetcher.can_render
    assert isinstance(fetcher._remote_browser, RemoteBrowser)
    await fetcher.aclose()

    without_browser = PageFetcher.from_settings(
        Settings(browser_service_url=SERVICE, browser_fallback=False)
    )
    assert without_browser._remote_browser is None
    await without_browser.aclose()
