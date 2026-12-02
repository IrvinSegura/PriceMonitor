"""Keeps downloads on the public internet (SSRF protection).

Product URLs come from users, and the monitor downloads them from inside your network: a URL
like http://192.168.1.1/ or http://db:5432/ would otherwise make it reach your router or the
database container. Every request, including each redirect hop, robots.txt and everything a
browser render loads, is checked against the addresses its host name resolves to.

Requests are checked twice: before they are sent, for a clear error, and when the connection
is opened, by `PinnedNetworkBackend`, which resolves the name itself, checks every address
and connects to one of those exact addresses. A DNS server that answers with a public address
for the check and a private one for the connection (DNS rebinding) gets nowhere. The browser
sends nothing itself: its requests go through the same guarded connections (see browser.py).
PM_ALLOW_PRIVATE_ADDRESSES=true turns all this off, for a single-user setup that tracks
pages on its own network.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from collections.abc import Awaitable, Callable, Iterable

import httpcore
import httpx

from price_monitor.scraping.errors import FetchError

logger = logging.getLogger(__name__)

_CACHE_SECONDS = 300.0

Resolver = Callable[[str, int], Awaitable[list[str]]]


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 zone like "%eth0"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class PublicAddressGuard:
    def __init__(
        self,
        *,
        resolve: Resolver = _resolve,
        clock: Callable[[], float] = time.monotonic,
        allow: Callable[[str], bool] = is_public_address,
    ) -> None:
        self._resolve = resolve
        self._clock = clock
        self._allow = allow
        # host -> (expires at, why it is refused or None if it is public)
        self._cache: dict[str, tuple[float, str | None]] = {}

    async def check_url(self, url: str) -> None:
        """Raises FetchError when the URL's host is, or resolves to, a non-public address."""
        parsed = httpx.URL(url)
        host = parsed.host
        if not host:
            raise FetchError(f"{url} has no host name")
        cached = self._cache.get(host)
        if cached is None or cached[0] <= self._clock():
            cached = (self._clock() + _CACHE_SECONDS, await self._refusal(host, parsed.port))
            self._cache[host] = cached
        if cached[1] is not None:
            raise FetchError(cached[1])

    async def public_addresses(self, host: str, port: int) -> list[str]:
        """The addresses `host` resolves to right now, all of them public, or FetchError.

        Never cached: this is what a connection is opened to. A failed lookup raises
        socket.gaierror as usual."""
        addresses = await self._resolve(host, port)
        refusal = self._refusal_for(host, addresses)
        if refusal is not None:
            raise FetchError(refusal)
        return addresses

    async def _refusal(self, host: str, port: int | None) -> str | None:
        try:
            addresses = await self._resolve(host, port or 443)
        except (socket.gaierror, UnicodeError):
            # Let the request itself fail with its usual "could not find the server" error.
            return None
        return self._refusal_for(host, addresses)

    def _refusal_for(self, host: str, addresses: list[str]) -> str | None:
        private = [address for address in addresses if not self._allow(address)]
        if private or not addresses:
            # The address stays in the log: shown to users, it would map the private network.
            logger.info("Refused %s: it resolves to %s", host, private[0] if private else "nothing")
            return (
                f"{host} points to a private or local address; only public websites can be tracked"
            )
        return None


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Opens connections only to addresses the guard has just checked.

    httpcore passes the host name here and still uses it for TLS (SNI and the certificate
    check), so connecting to the checked IP changes nothing else."""

    def __init__(
        self, guard: PublicAddressGuard, inner: httpcore.AsyncNetworkBackend | None = None
    ) -> None:
        self._guard = guard
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's signature
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            addresses = await self._guard.public_addresses(host, port)
        except (socket.gaierror, UnicodeError) as exc:
            # As httpcore reports it, so the fetcher still says "DNS lookup failed".
            raise httpcore.ConnectError(str(exc)) from exc
        last_error: Exception | None = None
        for address in dict.fromkeys(addresses):
            try:
                return await self._inner.connect_tcp(
                    address.split("%", 1)[0],
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc
        if last_error is None:  # public_addresses never returns an empty list
            raise FetchError(f"{host} has no address to connect to")
        raise last_error

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's signature
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise FetchError("Local sockets are never used for downloads")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def pinned_transport(guard: PublicAddressGuard, **options) -> httpx.AsyncHTTPTransport:
    """An httpx transport whose every connection goes through `PinnedNetworkBackend`."""
    transport = httpx.AsyncHTTPTransport(**options)
    # httpx has no option for it; the pool reads this attribute for each new connection.
    transport._pool._network_backend = PinnedNetworkBackend(guard)
    return transport
