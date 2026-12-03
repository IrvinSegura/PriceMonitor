"""The command line, run in-process against a throwaway SQLite database."""

import logging
from pathlib import Path

import pytest
from typer.testing import CliRunner

from price_monitor import __version__
from price_monitor.cli import _hide_query_strings, app
from price_monitor.config import get_settings

URL = "https://store.example/p/1"


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("PM_DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    # Explicit values win over any .env file in the working directory.
    monkeypatch.setenv("PM_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("PM_TELEGRAM_CHAT_ID", "")
    get_settings.cache_clear()
    runner = CliRunner()

    def invoke(*args: str, input: str | None = None):
        return runner.invoke(app, list(args), input=input)

    yield invoke
    get_settings.cache_clear()


def test_version(cli) -> None:
    result = cli("--version")

    assert result.exit_code == 0
    assert result.output.strip() == f"price-monitor {__version__}"


def test_add_list_target_and_remove(cli) -> None:
    added = cli("add", URL, "--name", "Laptop", "--target", "15000", "--skip-check")
    assert added.exit_code == 0, added.output
    assert "Tracking #1" in added.output

    listed = cli("list")
    assert "Laptop" in listed.output and "15,000.00" in listed.output

    assert cli("add", URL, "--skip-check").exit_code == 1  # duplicate

    assert "set to 900.00" in cli("target", "1", "900").output
    assert "cleared" in cli("target", "1", "off").output
    bad = cli("target", "1", "0")
    assert bad.exit_code == 1 and "greater than zero" in bad.output
    assert cli("target", "99", "100").exit_code == 1

    assert "paused" in cli("pause", "1").output
    assert "resumed" in cli("resume", "1").output

    assert cli("remove", "1", input="n\n").exit_code == 1  # confirmation declined
    assert "Removed #1" in cli("remove", "1", "--yes").output
    assert "No products yet" in cli("list").output


def test_invalid_url_is_rejected(cli) -> None:
    result = cli("add", "not-a-url", "--skip-check")

    assert result.exit_code == 1


def test_check_and_history_without_downloads(cli) -> None:
    checked = cli("check")
    assert checked.exit_code == 0, checked.output
    assert "No active products to check." in checked.output

    cli("add", URL, "--name", "Laptop", "--skip-check")
    assert cli("pause", "1").exit_code == 0
    # Paused, so the round has nothing to download.
    assert cli("check").exit_code == 0
    assert cli("history", "1").exit_code == 0
    assert cli("history", "99").exit_code == 1


def test_db_status_and_upgrade(cli) -> None:
    assert cli("db", "upgrade").exit_code == 0
    status = cli("db", "status")
    assert status.exit_code == 0 and "Up to date" in status.output


def test_test_alert_goes_to_the_console_without_telegram(cli) -> None:
    result = cli("test-alert")

    assert result.exit_code == 0
    assert "console" in result.output


def test_users_list_block_and_unblock(cli, tmp_path) -> None:
    from price_monitor.services import accounts
    from price_monitor.storage.database import create_session_factory

    sessions = create_session_factory(f"sqlite:///{tmp_path / 'cli.db'}")
    accounts.ensure_owner(sessions, None)
    accounts.register(sessions, chat_id="200", name="Ana", invite_code=None, registration="open")
    sessions.kw["bind"].dispose()

    listed = cli("users", "list")
    assert listed.exit_code == 0, listed.output
    assert "Owner" in listed.output and "admin" in listed.output and "Ana" in listed.output

    assert "Blocked #2 Ana" in cli("users", "block", "2").output
    assert "blocked" in cli("users", "list").output
    assert "Unblocked #2" in cli("users", "unblock", "2").output
    assert cli("users", "block", "1").exit_code == 1  # admins cannot be blocked
    assert cli("users", "block", "99").exit_code == 1


def test_users_invite_needs_telegram(cli) -> None:
    result = cli("users", "invite")

    assert result.exit_code == 1 and "PM_TELEGRAM_BOT_TOKEN" in result.output


def test_dashboard_serves_the_web_app(cli, monkeypatch) -> None:
    monkeypatch.setenv("PM_GOOGLE_CLIENT_ID", "id.apps.googleusercontent.com")
    monkeypatch.setenv("PM_GOOGLE_CLIENT_SECRET", "client-secret")
    get_settings.cache_clear()
    seen = {}

    def fake_run(web_app, **options):
        seen["app"], seen["options"] = web_app, options

    monkeypatch.setattr("uvicorn.run", fake_run)
    result = cli("dashboard", "--port", "9000")

    assert result.exit_code == 0, result.output
    assert seen["options"]["port"] == 9000 and seen["options"]["host"] == "127.0.0.1"
    assert seen["app"].state.sign_in.providers == ["google"]
    assert "client-secret" not in result.output


def test_dashboard_refuses_half_configured_sign_in(cli, monkeypatch) -> None:
    monkeypatch.setenv("PM_FACEBOOK_CLIENT_ID", "1234")
    get_settings.cache_clear()
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: pytest.fail("started anyway"))

    result = cli("dashboard")

    assert result.exit_code == 1 and "PM_FACEBOOK_CLIENT_SECRET" in result.output


_SOCKET = "/run/browser/browser.sock"
_TOKEN = "s3cret-s3cret-s3cret"


@pytest.mark.parametrize("args", [["--host", "192.168.1.20"], ["--socket", _SOCKET]])
def test_the_browser_service_needs_a_token_where_others_reach_it(cli, monkeypatch, args) -> None:
    monkeypatch.setattr("price_monitor.cli.sys.platform", "linux")
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: pytest.fail("started anyway"))

    result = cli("browser-service", *args)

    assert result.exit_code == 1 and "PM_BROWSER_SERVICE_TOKEN" in result.output


@pytest.mark.parametrize(
    ("args", "token", "where"),
    [
        (["--host", "127.0.0.1"], None, {"host": "127.0.0.1", "uds": None}),
        (
            ["--host", "192.168.1.20", "--ssl-certfile", "c.pem", "--ssl-keyfile", "k.pem"],
            _TOKEN,
            {"host": "192.168.1.20", "uds": None, "ssl_certfile": Path("c.pem")},
        ),
        (["--socket", _SOCKET], _TOKEN, {"uds": _SOCKET}),
    ],
)
def test_the_browser_service_starts_where_it_is_safe(cli, monkeypatch, args, token, where) -> None:
    monkeypatch.setattr("price_monitor.cli.sys.platform", "linux")
    if token is not None:
        monkeypatch.setenv("PM_BROWSER_SERVICE_TOKEN", token)
    get_settings.cache_clear()
    seen: dict = {}
    monkeypatch.setattr("uvicorn.run", lambda _app, **options: seen.update(options))

    result = cli("browser-service", *args)

    assert result.exit_code == 0, result.output
    assert where.items() <= seen.items()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--host", "192.168.1.20"], "HTTPS"),
        (["--host", "192.168.1.20", "--ssl-certfile", "c.pem"], "go together"),
        (["--socket", _SOCKET, "--ssl-certfile", "c.pem", "--ssl-keyfile", "k.pem"], "--host"),
    ],
)
def test_the_browser_service_serves_https_off_this_computer(
    cli, monkeypatch, args, message
) -> None:
    monkeypatch.setattr("price_monitor.cli.sys.platform", "linux")
    monkeypatch.setenv("PM_BROWSER_SERVICE_TOKEN", _TOKEN)
    get_settings.cache_clear()
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: pytest.fail("started anyway"))

    result = cli("browser-service", *args)

    assert result.exit_code == 1 and message in result.output


def test_the_browser_service_warns_when_private_addresses_are_allowed(cli, monkeypatch) -> None:
    monkeypatch.setenv("PM_ALLOW_PRIVATE_ADDRESSES", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: None)

    result = cli("browser-service", "--host", "127.0.0.1")

    assert result.exit_code == 0 and "PM_ALLOW_PRIVATE_ADDRESSES is on" in result.output


def test_the_browser_service_socket_needs_linux_or_macos(cli, monkeypatch) -> None:
    monkeypatch.setattr("price_monitor.cli.sys.platform", "win32")
    monkeypatch.setenv("PM_BROWSER_SERVICE_TOKEN", _TOKEN)
    get_settings.cache_clear()
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: pytest.fail("started anyway"))

    result = cli("browser-service", "--socket", _SOCKET)

    assert result.exit_code == 1 and "Unix socket" in result.output


def test_the_access_log_hides_query_strings() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1", "GET", "/?login=secret-token", "1.1", 303),
        None,
    )
    assert _hide_query_strings(record)
    message = record.getMessage()
    assert "secret-token" not in message and '"GET / HTTP/1.1"' in message


def test_health_fails_when_the_last_round_is_too_old(cli, tmp_path) -> None:
    from datetime import timedelta

    from price_monitor.storage.database import create_session_factory
    from price_monitor.storage.models import utcnow
    from price_monitor.storage.status import ROUND_FINISHED, StatusRepository

    assert "No round of checks has run yet" in cli("health").output
    sessions = create_session_factory(f"sqlite:///{tmp_path / 'cli.db'}")
    with sessions.begin() as session:
        StatusRepository(session).set(ROUND_FINISHED, utcnow() - timedelta(minutes=5))
    assert cli("health").exit_code == 0

    with sessions.begin() as session:
        StatusRepository(session).set(ROUND_FINISHED, utcnow() - timedelta(hours=5))
    stale = cli("health")
    assert stale.exit_code == 1 and "stopped or hung" in stale.output
    sessions.kw["bind"].dispose()


def test_db_backup_writes_a_copy(cli, tmp_path) -> None:
    cli("list")  # creates the database

    result = cli("db", "backup")

    assert result.exit_code == 0, result.output
    [copy] = (tmp_path / "backups").iterdir()
    assert copy.name.startswith("price-monitor-") and copy.suffix == ".db"


def test_a_check_from_cron_runs_the_daily_maintenance(cli, tmp_path) -> None:
    first = cli("check")
    assert first.exit_code == 0, first.output
    assert "Maintenance:" in first.output and "Backup written" in first.output

    assert "Maintenance:" not in cli("check").output  # once a day


def test_seed_reports_each_store(cli, monkeypatch) -> None:
    from decimal import Decimal

    from price_monitor import cli as commands
    from price_monitor.scraping.extractors import ExtractedPrice
    from price_monitor.services.products import AddedProduct
    from price_monitor.services.seed import REAL_PRODUCTS, SeedResult

    async def fake_seed(_sessions, _user_id):
        price = ExtractedPrice(price=Decimal("1699"), currency="MXN", source="json-ld")
        added = AddedProduct(id=1, name="Echo Dot", extracted=price, rendered=False)
        return [
            SeedResult(REAL_PRODUCTS[0], added=added),
            SeedResult(REAL_PRODUCTS[1], already_tracked=True),
            SeedResult(REAL_PRODUCTS[2], problem="HTTP 403"),
        ]

    monkeypatch.setattr(commands, "_seed", fake_seed)
    result = cli("seed")

    assert result.exit_code == 0, result.output
    assert "Tracking #1 Echo Dot at 1,699.00 MXN" in result.output
    assert "Already tracked:" in result.output and "HTTP 403" in result.output
    assert "1 added, 1 failed." in result.output
    assert cli("seed", "--user", "99").exit_code == 1


def test_settings_refuse_a_history_longer_than_its_window() -> None:
    import pydantic

    from price_monitor.config import Settings

    with pytest.raises(pydantic.ValidationError, match="PM_MIN_HISTORY_DAYS"):
        Settings(min_history_days=90, reference_window_days=60)
