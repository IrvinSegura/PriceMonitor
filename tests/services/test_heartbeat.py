"""The dead man's switch ping after each round of checks."""

import logging

import httpx

from fakes import product_page, track
from price_monitor.config import Settings
from price_monitor.core.insights import InsightRules
from price_monitor.services.checker import PriceChecker
from price_monitor.services.heartbeat import heartbeat_of, pinger

URL = "https://store.example/p/1"
PING = "https://hc-ping.example/secret-token"


def test_no_url_or_a_bad_one_sends_no_pings(caplog) -> None:
    assert pinger("") is None
    with caplog.at_level(logging.ERROR):
        assert pinger("ftp://hc-ping.example/secret-token") is None
    assert "PM_HEARTBEAT_URL" in caplog.text and "secret-token" not in caplog.text
    assert heartbeat_of(Settings(heartbeat_url=None)) is None


async def test_the_ping_fetches_the_url() -> None:
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200)

    ping = pinger(PING, transport=httpx.MockTransport(answer))
    assert ping is not None

    await ping()

    assert seen == [PING]


async def test_a_failed_ping_never_raises_or_logs_the_token(caplog) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    ping = pinger(PING, transport=httpx.MockTransport(refuse))
    assert ping is not None
    with caplog.at_level(logging.WARNING):
        await ping()
    assert "ConnectError" in caplog.text and "secret-token" not in caplog.text

    ping = pinger(PING, transport=httpx.MockTransport(lambda _request: httpx.Response(404)))
    assert ping is not None
    with caplog.at_level(logging.WARNING):
        await ping()
    assert "HTTP 404" in caplog.text and "secret-token" not in caplog.text


def test_the_url_is_a_secret_in_the_settings() -> None:
    settings = Settings(heartbeat_url=PING)
    assert "secret-token" not in repr(settings)
    assert heartbeat_of(settings) is not None


async def test_only_full_rounds_ping(session_factory, source, notifier) -> None:
    with session_factory.begin() as session:
        track(session, url=URL)
    source.pages[URL] = product_page("100")
    pings = []

    async def heartbeat() -> None:
        pings.append(1)

    checker = PriceChecker(
        session_factory, source, notifier, rules=InsightRules(), heartbeat=heartbeat
    )
    await checker.check_all(user_id=1)  # a /check from Telegram: not the monitor's round
    assert pings == []
    await checker.check_all()
    assert pings == [1]
