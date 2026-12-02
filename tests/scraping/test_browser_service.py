"""The browser service and the monitor's client for it: pages rendered in another process."""

import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

from price_monitor.config import Settings
from price_monitor.scraping.addresses import PublicAddressGuard
from price_monitor.scraping.browser_service import create_browser_app
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.fetcher import MAX_RESPONSE_BYTES, PageFetcher
from price_monitor.scraping.remote_browser import RemoteBrowser

PRODUCT_URL = "https://store.example/p/1"
SERVICE = "http://browser:8502"


class FakeRenderer:
    def __init__(self, html: str = "<html>rendered</html>", error: str | None = None) -> None:
        self.html = html
        self.error = error
        self.calls: list[tuple[str, str | None]] = []
        self.closed = False

    async def render(self, url: str, *, wait_for: str | None = None) -> str:
        self.calls.append((url, wait_for))
        if self.error is not None:
            raise FetchError(self.error)
        return self.html

    async def aclose(self) -> None:
        self.closed = True


# The service


def test_the_service_renders_a_page() -> None:
    renderer = FakeRenderer()
    with TestClient(create_browser_app(Settings(), renderer=renderer)) as client:
        answer = client.post("/render", json={"url": PRODUCT_URL, "wait_for": ".price"})
        assert client.get("/health").text == "ok"

    assert answer.status_code == 200 and answer.text == "<html>rendered</html>"
    assert renderer.calls == [(PRODUCT_URL, ".price")]
    assert renderer.closed  # its browser stops with it


def test_the_service_says_why_a_page_could_not_be_rendered() -> None:
    renderer = FakeRenderer(error="robots.txt disallows fetching it")
    with TestClient(create_browser_app(Settings(), renderer=renderer)) as client:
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
    with TestClient(create_browser_app(Settings(), renderer=renderer)) as client:
        answer = client.post("/render", content=body, headers={"content-type": "application/json"})

    assert answer.status_code == 400
    assert renderer.calls == []


def test_the_service_takes_json_only() -> None:
    renderer = FakeRenderer()
    with TestClient(create_browser_app(Settings(), renderer=renderer)) as client:
        # What a page in a browser can post without a CORS preflight.
        answer = client.post(
            "/render",
            content=json.dumps({"url": PRODUCT_URL}),
            headers={"content-type": "text/plain"},
        )

    assert answer.status_code == 415
    assert renderer.calls == []


async def test_a_busy_service_says_so_instead_of_queueing_forever() -> None:
    release = asyncio.Event()

    class SlowRenderer(FakeRenderer):
        async def render(self, url: str, *, wait_for: str | None = None) -> str:
            await release.wait()
            return await super().render(url, wait_for=wait_for)

    settings = Settings(max_browser_pages=1, browser_timeout_seconds=0.05)
    app = create_browser_app(settings, renderer=SlowRenderer())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://browser") as client:
        first = asyncio.create_task(client.post("/render", json={"url": PRODUCT_URL}))
        await asyncio.sleep(0.01)  # it holds the only page
        busy = await client.post("/render", json={"url": PRODUCT_URL})
        release.set()
        assert (await first).status_code == 200

    assert busy.status_code == 503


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


@pytest.mark.parametrize(
    ("answer", "message"),
    [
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
