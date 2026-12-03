import asyncio
import socket
from collections.abc import AsyncIterator

import httpx
import pytest

from price_monitor.scraping.fetcher import (
    ROBOTS_CACHE_SECONDS,
    ROBOTS_MAX_BYTES,
    ROBOTS_RETRY_SECONDS,
    FetchError,
    PageFetcher,
)

PRODUCT_URL = "https://store.example/p/1"


async def no_sleep(_seconds: float) -> None:
    return None


def make_fetcher(handler, **overrides) -> PageFetcher:
    options = {
        "user_agent": "test-agent",
        "timeout_seconds": 5,
        "max_concurrency": 2,
        "min_seconds_between_same_host": 0,
        "max_attempts": 3,
        "respect_robots_txt": True,
        "transport": httpx.MockTransport(handler),
        "sleep": no_sleep,
    }
    return PageFetcher(**(options | overrides))


async def test_returns_page_html() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="<html>ok</html>")

    async with make_fetcher(handler) as fetcher:
        assert await fetcher.fetch(PRODUCT_URL) == "<html>ok</html>"


async def test_retries_temporary_errors_then_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls += 1
        if calls < 3:
            return httpx.Response(503, headers={"Retry-After": "1"})
        return httpx.Response(200, text="third time lucky")

    async with make_fetcher(handler) as fetcher:
        assert await fetcher.fetch(PRODUCT_URL) == "third time lucky"
    assert calls == 3


async def test_gives_up_after_max_attempts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        raise httpx.ConnectError("boom", request=request)

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchError, match="after 3 attempts"):
            await fetcher.fetch(PRODUCT_URL)


async def test_does_not_retry_client_errors() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls += 1
        return httpx.Response(404)

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchError, match="HTTP 404"):
            await fetcher.fetch(PRODUCT_URL)
    assert calls == 1


async def test_respects_robots_txt() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /p/\n")
        pytest.fail("the product page must not be requested")

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchError, match=r"robots\.txt"):
            await fetcher.fetch(PRODUCT_URL)


async def test_an_endless_robots_txt_is_read_only_up_to_its_limit() -> None:
    sent = 0

    async def endless():
        nonlocal sent
        yield b"User-agent: *\nDisallow: /p/\n"
        while True:
            sent += 1
            yield b"#" * 1024 + b"\n"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, content=endless())
        pytest.fail("the product page must not be requested")

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchError, match=r"robots\.txt"):
            await fetcher.fetch(PRODUCT_URL)

    assert sent * 1025 <= ROBOTS_MAX_BYTES + 1025


async def test_robots_txt_can_be_ignored() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path != "/robots.txt"
        return httpx.Response(200, text="ok")

    async with make_fetcher(handler, respect_robots_txt=False) as fetcher:
        assert await fetcher.fetch(PRODUCT_URL) == "ok"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_unreachable_robots_txt_allows_nothing_until_it_can_be_read() -> None:
    robots_status = 503
    pages = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pages
        if request.url.path == "/robots.txt":
            return httpx.Response(robots_status)
        pages += 1
        return httpx.Response(200, text="ok")

    clock = Clock()
    async with make_fetcher(handler, clock=clock) as fetcher:
        with pytest.raises(FetchError, match=r"could not be read \(HTTP 503\)"):
            await fetcher.fetch(PRODUCT_URL)
        robots_status = 404
        with pytest.raises(FetchError, match="could not be read"):  # still cached
            await fetcher.fetch(PRODUCT_URL)
        clock.now += ROBOTS_RETRY_SECONDS
        assert await fetcher.fetch(PRODUCT_URL) == "ok"
    assert pages == 1


async def test_robots_txt_is_read_again_after_a_day() -> None:
    rules = "User-agent: *\nAllow: /\n"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=rules)
        return httpx.Response(200, text="ok")

    clock = Clock()
    async with make_fetcher(handler, clock=clock) as fetcher:
        assert await fetcher.fetch(PRODUCT_URL) == "ok"
        rules = "User-agent: *\nDisallow: /\n"
        assert await fetcher.fetch(PRODUCT_URL) == "ok"
        clock.now += ROBOTS_CACHE_SECONDS
        with pytest.raises(FetchError, match="disallows"):
            await fetcher.fetch(PRODUCT_URL)


async def test_redirects_are_checked_against_robots_txt() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        if request.url.path == "/p/1":
            return httpx.Response(301, headers={"Location": "/p/2"})
        if request.url.path == "/p/2":
            return httpx.Response(302, headers={"Location": "/private/2"})
        pytest.fail("a disallowed page was requested")

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchError, match=r"disallows .*/private/2 \(redirected from"):
            await fetcher.fetch(PRODUCT_URL)
    assert requested == ["/robots.txt", "/p/1", "/p/2"]


async def test_follows_allowed_redirects_and_stops_on_loops() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "cdn.example":
            return httpx.Response(200, text="moved here")
        if request.url.path == "/p/1":
            return httpx.Response(301, headers={"Location": "https://cdn.example/p/1"})
        return httpx.Response(302, headers={"Location": "/loop"})

    async with make_fetcher(handler) as fetcher:
        assert await fetcher.fetch(PRODUCT_URL) == "moved here"
        with pytest.raises(FetchError, match="Too many redirects"):
            await fetcher.fetch("https://store.example/loop")


async def test_unknown_host_is_not_retried() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls += 1
        raise httpx.ConnectError("getaddrinfo failed", request=request) from socket.gaierror(
            11001, "getaddrinfo failed"
        )

    async with make_fetcher(handler) as fetcher:
        with pytest.raises(FetchError, match=r"Could not find the server store\.example"):
            await fetcher.fetch(PRODUCT_URL)
    assert calls == 1


class _Trickle(httpx.AsyncByteStream):
    """A page sent a byte at a time, each in time for the read timeout, forever."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            yield b"x"
            await asyncio.sleep(0.001)


async def test_a_page_sent_a_byte_at_a_time_is_given_up_in_time() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path == "/p/2":
            return httpx.Response(200, text="<html>ok</html>")
        return httpx.Response(200, stream=_Trickle())

    async with make_fetcher(handler, timeout_seconds=0.01, max_concurrency=1) as fetcher:
        with pytest.raises(FetchError, match="took too long"):
            await asyncio.wait_for(fetcher.fetch(PRODUCT_URL), 5)
        # Its download slot, the only one, was given back.
        assert (
            await asyncio.wait_for(fetcher.fetch("https://store.example/p/2"), 5)
            == "<html>ok</html>"
        )


async def test_requests_at_once_share_one_robots_txt_load() -> None:
    robots_loads = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal robots_loads
        if request.url.path == "/robots.txt":
            robots_loads += 1
            await asyncio.sleep(0.01)
            return httpx.Response(404)
        return httpx.Response(200, text="<html>ok</html>")

    async with make_fetcher(handler) as fetcher:
        pages = [f"https://store.example/p/{n}" for n in range(3)]
        await asyncio.gather(*(fetcher.fetch(page) for page in pages))
    assert robots_loads == 1


async def test_a_robots_txt_sent_a_byte_at_a_time_allows_nothing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_Trickle())

    async with make_fetcher(handler, timeout_seconds=0.01) as fetcher:
        with pytest.raises(FetchError, match=r"could not be read \(took too long\)"):
            await asyncio.wait_for(fetcher.fetch(PRODUCT_URL), 5)


async def test_a_store_with_many_requests_keeps_no_slot_from_another_store() -> None:
    done: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="<html>ok</html>")

    async def fetch(fetcher: PageFetcher, url: str) -> None:
        await fetcher.fetch(url)
        done.append(url)

    fetcher = make_fetcher(
        handler, max_concurrency=2, min_seconds_between_same_host=0.02, sleep=asyncio.sleep
    )
    async with fetcher:
        busy_store = [fetch(fetcher, f"https://a.example/p/{n}") for n in range(8)]
        other = fetch(fetcher, "https://b.example/p/1")
        await asyncio.gather(*busy_store, other)

    # The other store's page comes while the busy one still waits for its turns, which
    # hold no download slot meanwhile.
    assert done.index("https://b.example/p/1") <= 2


async def test_closing_tells_who_waits_for_robots_txt_instead_of_cancelling_them() -> None:
    hang = asyncio.Event()  # never set: robots.txt never comes

    async def handler(request: httpx.Request) -> httpx.Response:
        await hang.wait()
        return httpx.Response(404)

    fetcher = make_fetcher(handler)
    waiting = asyncio.create_task(fetcher.fetch(PRODUCT_URL))
    await asyncio.sleep(0.01)
    await fetcher.aclose()

    with pytest.raises(FetchError, match="shutting down"):
        await waiting
    with pytest.raises(FetchError, match="shutting down"):  # and nothing new starts
        await fetcher.fetch("https://other.example/p/1")
