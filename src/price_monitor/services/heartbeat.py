"""A dead man's switch: a URL fetched after every round of checks.

A service such as healthchecks.io, Uptime Kuma or Better Stack expects the pings and alerts
you when they stop, which also covers what the monitor cannot report itself: the server or
Docker down, the network gone, the database unreachable. The URL holds the service's secret
token, so it is never logged."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from price_monitor.config import Settings

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 10.0

# Pings once; never raises, since a missed ping must not stop the monitor.
Ping = Callable[[], Awaitable[None]]


def pinger(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> Ping | None:
    """A ping for `url`, or None when it is empty or not an http(s) address."""
    if not url:
        return None
    if urlsplit(url).scheme not in ("http", "https"):
        logger.error("PM_HEARTBEAT_URL must start with https:// (or http://); no pings sent")
        return None
    try:
        httpx.URL(url)
    except httpx.InvalidURL:
        # Raised by every ping otherwise, after each round; never the URL itself (its token).
        logger.error("PM_HEARTBEAT_URL is not a valid address; no pings sent")
        return None

    async def ping() -> None:
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT_SECONDS, transport=transport, follow_redirects=True
            ) as client:
                response = await client.get(url)
            if response.is_error:
                logger.warning("The heartbeat ping got HTTP %d", response.status_code)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            # Only the error's type: its message would contain the URL and its token.
            logger.warning("The heartbeat ping failed: %s", type(exc).__name__)

    return ping


def heartbeat_of(settings: Settings) -> Ping | None:
    """The PM_HEARTBEAT_URL ping, or None when it is not set."""
    url = settings.heartbeat_url.get_secret_value() if settings.heartbeat_url else ""
    return pinger(url)
