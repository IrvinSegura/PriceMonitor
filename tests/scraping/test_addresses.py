"""Downloads stay on the public internet: user-supplied URLs must not reach the local network."""

import socket

import httpcore
import httpx
import pytest

from price_monitor.scraping.addresses import (
    PinnedNetworkBackend,
    PublicAddressGuard,
    is_public_address,
)
from price_monitor.scraping.fetcher import MAX_RESPONSE_BYTES, FetchError, PageFetcher


def resolver(table: dict[str, list[str]], calls: list[str] | None = None):
    async def resolve(host: str, _port: int) -> list[str]:
        if calls is not None:
            calls.append(host)
        if host not in table:
            raise socket.gaierror("unknown host")
        return table[host]

    return resolve


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.215.14", True),
        ("2606:4700::6810:84e5", True),
        ("127.0.0.1", False),
        ("10.0.0.5", False),
        ("172.18.0.2", False),  # a Docker network, where the database lives
        ("192.168.1.1", False),
        ("169.254.169.254", False),  # cloud metadata endpoint
        ("100.64.0.1", False),  # carrier-grade NAT
        ("0.0.0.0", False),  # noqa: S104 - a value under test, not a bind address
        ("::1", False),
        ("fe80::1%eth0", False),
        ("fd00::1", False),
        ("::ffff:127.0.0.1", False),  # IPv4-mapped loopback
        ("224.0.0.1", False),
    ],
)
def test_is_public_address(address, public) -> None:
    assert is_public_address(address) is public


async def test_refuses_hosts_that_resolve_to_private_addresses() -> None:
    guard = PublicAddressGuard(
        resolve=resolver({"store.example": ["93.184.215.14"], "router.example": ["192.168.1.1"]})
    )

    await guard.check_url("https://store.example/p/1")
    with pytest.raises(FetchError, match="private or local address"):
        await guard.check_url("http://router.example/admin")


async def test_one_private_address_among_public_ones_is_enough_to_refuse() -> None:
    guard = PublicAddressGuard(resolve=resolver({"mixed.example": ["93.184.215.14", "10.0.0.1"]}))

    with pytest.raises(FetchError):
        await guard.check_url("https://mixed.example/")


async def test_unknown_hosts_fail_later_with_the_usual_error() -> None:
    guard = PublicAddressGuard(resolve=resolver({}))

    await guard.check_url("https://does-not-exist.example/")  # no FetchError from the guard


async def test_answers_are_cached_for_a_while() -> None:
    calls: list[str] = []
    now = [0.0]
    guard = PublicAddressGuard(
        resolve=resolver({"store.example": ["93.184.215.14"]}, calls), clock=lambda: now[0]
    )

    await guard.check_url("https://store.example/a")
    await guard.check_url("https://store.example/b")
    assert calls == ["store.example"]
    now[0] += 301
    await guard.check_url("https://store.example/c")
    assert calls == ["store.example", "store.example"]


def _fetcher(handler, guard: PublicAddressGuard) -> PageFetcher:
    return PageFetcher(
        user_agent="test-agent",
        timeout_seconds=5,
        max_concurrency=2,
        min_seconds_between_same_host=0,
        max_attempts=1,
        respect_robots_txt=False,
        public_only=True,
        address_guard=guard,
        transport=httpx.MockTransport(handler),
    )


async def test_the_fetcher_checks_every_redirect_hop() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.host == "store.example":
            return httpx.Response(302, headers={"Location": "http://internal.example/secret"})
        return httpx.Response(200, text="secret")

    guard = PublicAddressGuard(
        resolve=resolver({"store.example": ["93.184.215.14"], "internal.example": ["10.1.2.3"]})
    )
    async with _fetcher(handler, guard) as fetcher:
        with pytest.raises(FetchError, match="private or local address"):
            await fetcher.fetch("https://store.example/p/1")

    assert requested == ["https://store.example/p/1"]  # the internal host was never contacted


async def test_the_fetcher_refuses_a_private_ip_before_connecting() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not connect")

    async def resolve_literal(host: str, _port: int) -> list[str]:
        return [host]  # what getaddrinfo answers for an IP address

    async with _fetcher(handler, PublicAddressGuard(resolve=resolve_literal)) as fetcher:
        with pytest.raises(FetchError, match=r"192.168.0.10"):
            await fetcher.fetch("http://192.168.0.10/")


# Connections go only to the addresses just checked


async def test_a_name_that_changes_its_answer_is_refused_when_connecting(caplog) -> None:
    # DNS rebinding: public for the check before the request, private for the connection.
    answers = iter([["93.184.215.14"], ["10.0.0.1"]])

    async def rebinding(_host: str, _port: int) -> list[str]:
        return next(answers)

    guard = PublicAddressGuard(resolve=rebinding)
    async with PageFetcher(
        user_agent="test-agent",
        timeout_seconds=5,
        max_concurrency=1,
        min_seconds_between_same_host=0,
        max_attempts=1,
        respect_robots_txt=False,
        public_only=True,
        address_guard=guard,
    ) as fetcher:
        with caplog.at_level("INFO"), pytest.raises(FetchError, match="private") as refused:
            await fetcher.fetch("http://rebind.example/")

    # Users never see the address, which would map the private network for them; the log does.
    assert "10.0.0.1" not in str(refused.value)
    assert "rebind.example" in caplog.text and "10.0.0.1" in caplog.text


class _Inner(httpcore.AsyncNetworkBackend):
    def __init__(self) -> None:
        self.connected: list[str] = []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):  # noqa: ASYNC109
        self.connected.append(host)
        raise httpcore.ConnectError("test: no network")


async def test_the_pinned_backend_connects_to_the_checked_address() -> None:
    inner = _Inner()
    backend = PinnedNetworkBackend(
        PublicAddressGuard(resolve=resolver({"store.example": ["93.184.215.14"]})), inner
    )

    with pytest.raises(httpcore.ConnectError):
        await backend.connect_tcp("store.example", 443)
    assert inner.connected == ["93.184.215.14"]  # the address, not the name


async def test_the_pinned_backend_never_connects_to_a_private_address() -> None:
    inner = _Inner()
    backend = PinnedNetworkBackend(
        PublicAddressGuard(resolve=resolver({"db": ["172.18.0.2"]})), inner
    )

    with pytest.raises(FetchError, match="private or local address"):
        await backend.connect_tcp("db", 5432)
    with pytest.raises(httpcore.ConnectError) as failed:  # reported as a DNS failure
        await backend.connect_tcp("missing.example", 443)
    assert isinstance(failed.value.__cause__, socket.gaierror)
    assert inner.connected == []


async def test_huge_answers_are_not_read() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1))

    guard = PublicAddressGuard(resolve=resolver({"store.example": ["93.184.215.14"]}))
    async with _fetcher(handler, guard) as fetcher:
        with pytest.raises(FetchError, match="larger than"):
            await fetcher.fetch("https://store.example/big")
