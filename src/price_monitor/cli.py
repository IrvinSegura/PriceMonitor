"""Command line interface: `price-monitor --help`.

Product commands act as the owner (the admin linked to PM_TELEGRAM_CHAT_ID); `check` and
`browser` work on any product, and `users` manages everyone's accounts."""

import asyncio
import atexit
import importlib.util
import logging
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.markup import escape
from rich.table import Table
from sqlalchemy import create_engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from price_monitor import __version__
from price_monitor.config import LOOPBACK_HOSTS, UNIX_SOCKET_SCHEME, get_settings
from price_monitor.core.money import format_money
from price_monitor.scraping.extractors import PriceNotFoundError
from price_monitor.scraping.fetcher import FetchError, PageFetcher
from price_monitor.services import accounts, products
from price_monitor.services.accounts import Account
from price_monitor.services.backups import BackupError, back_up
from price_monitor.services.checker import CheckResult, PriceChecker
from price_monitor.services.maintenance import MaintenanceReport, run_maintenance_if_due
from price_monitor.services.notifications import NotificationError, build_notifier
from price_monitor.services.products import (
    AddedProduct,
    InvalidInputError,
    add_product,
    parse_target_price,
)
from price_monitor.services.reports import build_report
from price_monitor.services.scheduler import run_forever
from price_monitor.services.seed import SeedResult, seed_real_products
from price_monitor.services.watchdog import monitor_health
from price_monitor.storage.database import (
    SchemaOutdatedError,
    SchemaStatus,
    create_session_factory,
    schema_status,
    upgrade_database,
)
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import (
    DuplicateProductError,
    ProductNotFoundError,
    ProductRepository,
)
from price_monitor.storage.status import BACKUP, StatusRepository
from price_monitor.storage.users import UserNotFoundError, UserRepository
from price_monitor.telegram.api import fetch_bot_username

app = typer.Typer(
    help="Track product prices across online stores and get alerted on real price drops.",
    no_args_is_help=True,
)
db_app = typer.Typer(help="Database schema: upgrade it or see its version.", no_args_is_help=True)
app.add_typer(db_app, name="db")
users_app = typer.Typer(help="Accounts: list, invite and block users.", no_args_is_help=True)
app.add_typer(users_app, name="users")
console = Console()


def _show_version(value: bool) -> None:
    if value:
        console.print(f"price-monitor {__version__}")
        raise typer.Exit


@app.callback()
def main(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show debug logs.")] = False,
    _version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_show_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False)],
    )
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
    for noisy in ("httpx", "httpcore", "apscheduler", "alembic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.command()
def add(
    url: Annotated[str, typer.Argument(help="Product page URL.")],
    name: Annotated[
        str | None, typer.Option(help="Display name. Defaults to the page title.")
    ] = None,
    target: Annotated[
        str | None, typer.Option(help="Alert when the price reaches this value.")
    ] = None,
    selector: Annotated[
        str | None,
        typer.Option(help="CSS selector of the price, for sites without structured data."),
    ] = None,
    skip_check: Annotated[
        bool, typer.Option("--skip-check", help="Save without downloading the page first.")
    ] = False,
    browser: Annotated[
        bool,
        typer.Option(
            "--browser",
            help="Always read the price with a headless browser. Normally only used when "
            "the HTML has no price.",
        ),
    ] = False,
) -> None:
    """Start tracking a product. The page is checked first so broken URLs are caught early."""
    try:
        target_price = parse_target_price(target) if target else None
        with console.status("Reading the product page..."):
            added = asyncio.run(
                _add_product(
                    url=url,
                    name=name,
                    target_price=target_price,
                    css_selector=selector,
                    force_browser=browser,
                    check_page=not skip_check,
                )
            )
    except (InvalidInputError, DuplicateProductError) as exc:
        _fail(str(exc))
    except (FetchError, PriceNotFoundError) as exc:
        _fail(f"{exc}\nFix the URL or selector, or pass --skip-check to save it anyway.")

    console.print(f"[green]Tracking #{added.id}:[/green] {escape(added.name)}")
    if added.extracted:
        extracted = added.extracted
        console.print(
            f"Current price: [bold]{format_money(extracted.price, extracted.currency)}[/bold] "
            f"(found via {extracted.source}"
            f"{', after rendering the page in a browser' if added.rendered else ''})"
        )
    if added.target_already_met:
        console.print(f"[yellow]{products.ALREADY_MET}[/yellow]")


@app.command("list")
def list_products() -> None:
    """Show your tracked products with their latest and lowest prices."""
    sessions = _sessions()
    owner = _owner(sessions)
    with sessions() as session:
        repository = ProductRepository(session)
        subscriptions = repository.subscriptions_of(owner.id)
        summaries = repository.summaries(product_ids=[s.product_id for s in subscriptions])

    if not subscriptions:
        console.print("No products yet. Add one with: price-monitor add <url>")
        return

    table = Table("ID", "Product", "Last price", "Lowest", "Target", "Checked (UTC)", "Status")
    for subscription in subscriptions:
        product = subscription.product
        summary = summaries.get(product.id)
        currency = summary.last_currency if summary else None
        target_price = subscription.target_price
        if not subscription.is_active:
            status = "[dim]paused[/dim]"
        elif product.last_error:
            status = f"[red]failing x{product.consecutive_failures}[/red]"
        else:
            status = "[green]ok[/green]"
        if product.needs_browser:
            status += " [dim](browser)[/dim]"
        table.add_row(
            str(product.id),
            escape(product.name[:60]),
            format_money(summary.last_price, currency) if summary else "-",
            format_money(summary.lowest_price, currency) if summary else "-",
            format_money(target_price, currency) if target_price else "-",
            f"{product.last_checked_at:%Y-%m-%d %H:%M}" if product.last_checked_at else "-",
            status,
        )
    console.print(table)


@app.command()
def history(
    product_id: Annotated[int, typer.Argument(help="Product ID from `list`.")],
    limit: Annotated[int, typer.Option(min=1, help="How many recent prices to show.")] = 20,
) -> None:
    """Show the recorded prices of one product, newest first, and how today's price compares."""
    settings = get_settings()
    sessions = _sessions()
    owner = _owner(sessions)
    with sessions() as session:
        repository = ProductRepository(session)
        try:
            subscription = repository.get_subscription(owner.id, product_id)
        except ProductNotFoundError as exc:
            _fail(str(exc))
        product = subscription.product
        observations = repository.history(product_id, limit=limit)
        report = build_report(
            repository, subscription, now=utcnow(), rules=settings.insight_rules(), since=utcnow()
        )

    table = Table("Observed (UTC)", "Price", "Source", title=escape(product.name))
    for observation in observations:
        table.add_row(
            f"{observation.observed_at:%Y-%m-%d %H:%M}",
            format_money(observation.price, observation.currency),
            observation.source,
        )
    console.print(table)
    assessment = report.assessment
    if assessment and assessment.reference_price is not None:
        console.print(
            f"Usual price: {format_money(assessment.reference_price, report.currency)} "
            f"({-(assessment.percent_below_reference or 0):+}% now) - {assessment.verdict.value}"
        )
    elif assessment:
        console.print(f"Usual price: not known yet ({assessment.verdict.value})")
    if product.last_error:
        console.print(f"[red]Last error:[/red] {escape(product.last_error)}")


@app.command()
def check(
    product_id: Annotated[
        int | None, typer.Option("--id", help="Check only this product (even if paused).")
    ] = None,
) -> None:
    """Check prices once now and send any alerts."""
    try:
        results = asyncio.run(_check_once(product_id))
    except ProductNotFoundError as exc:
        _fail(str(exc))
    _print_results(results)
    if product_id is None:
        # Run from cron instead of `run`, this is the only place the daily upkeep happens.
        report = run_maintenance_if_due(_sessions(), get_settings())
        if report is not None:
            _print_maintenance(report)


def _print_maintenance(report: MaintenanceReport) -> None:
    console.print(
        f"Maintenance: dropped {report.compacted} repeated price checks and "
        f"{report.expired_sign_ins} expired sign-ins."
    )
    if report.backup is not None:
        console.print(f"[green]Backup written to {escape(str(report.backup))}[/green]")
    if report.backup_error is not None:
        console.print(f"[red]Backup failed:[/red] {escape(report.backup_error)}")


@app.command()
def health() -> None:
    """Fail when the monitor's last round of checks is too old (for container health checks)."""
    settings = get_settings()
    status = monitor_health(_sessions(), settings, now=utcnow())
    if status.last_round is None:
        console.print("No round of checks has run yet.")
        return
    when = f"{status.last_round:%Y-%m-%d %H:%M} UTC"
    if status.stale:
        console.print(f"[red]The monitor's last round was at {when}: it stopped or hung.[/red]")
        raise typer.Exit(1)
    console.print(f"[green]OK[/green]: last round at {when}.")


@app.command()
def run() -> None:
    """Keep checking prices on the configured interval until stopped with Ctrl+C."""
    settings = get_settings()
    if not settings.telegram_enabled:
        console.print("[yellow]Telegram is not configured; alerts will be printed here.[/yellow]")
    try:
        asyncio.run(run_forever(settings))
    except KeyboardInterrupt:
        console.print("Stopped.")


@app.command()
def target(
    product_id: Annotated[int, typer.Argument(help="Product ID from `list`.")],
    price: Annotated[str, typer.Argument(help='Target price, e.g. 1299.90, or "off" to clear it.')],
) -> None:
    """Set or clear the price that triggers a "target reached" alert."""
    try:
        target_price = None if price.lower() in ("off", "none", "-") else parse_target_price(price)
    except InvalidInputError as exc:
        _fail(str(exc))
    sessions = _sessions()
    owner = _owner(sessions)
    try:
        changed = products.set_target(
            sessions, user_id=owner.id, product_id=product_id, target_price=target_price
        )
    except ProductNotFoundError as exc:
        _fail(str(exc))
    if target_price is None:
        console.print(f"Target cleared for #{product_id}.")
        return
    price = format_money(target_price, changed.currency)
    console.print(f"Target for #{product_id} set to {price}.")
    if changed.already_met:
        console.print(f"[yellow]{products.ALREADY_MET}[/yellow]")


@app.command()
def pause(product_id: Annotated[int, typer.Argument(help="Product ID from `list`.")]) -> None:
    """Stop checking a product without deleting its history."""
    _set_active(product_id, active=False)


@app.command()
def resume(product_id: Annotated[int, typer.Argument(help="Product ID from `list`.")]) -> None:
    """Resume checking a paused product."""
    _set_active(product_id, active=True)


@app.command("browser")
def use_browser(
    product_id: Annotated[int, typer.Argument(help="Product ID from `list`.")],
    on: Annotated[
        bool, typer.Option("--on/--off", help="Read the price with a browser, or download only.")
    ] = True,
) -> None:
    """Choose whether a product's price is read with a headless browser.

    Set automatically when the page only shows its price after running JavaScript; use --off
    if the store now publishes it in the HTML, which is much cheaper to check."""
    try:
        products.set_browser(_sessions(), product_id=product_id, browser=on)
    except ProductNotFoundError as exc:
        _fail(str(exc))
    how = "with a browser" if on else "from the downloaded HTML (browser only as a fallback)"
    console.print(f"#{product_id} will be read {how}.")


@app.command()
def remove(
    product_id: Annotated[int, typer.Argument(help="Product ID from `list`.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip the confirmation.")] = False,
) -> None:
    """Stop tracking a product. Its price history is deleted once nobody else tracks it."""
    sessions = _sessions()
    owner = _owner(sessions)
    try:
        found = products.find_product(sessions, user_id=owner.id, product_id=product_id)
        if not yes and not typer.confirm(f"Stop tracking {found.name!r}?"):
            raise typer.Abort()
        removed = products.remove_product(sessions, user_id=owner.id, product_id=product_id)
    except ProductNotFoundError as exc:
        _fail(str(exc))
    console.print(
        f"Removed #{product_id}." + (" Its price history was deleted." if removed.deleted else "")
    )


@app.command()
def seed(
    user: Annotated[
        int | None,
        typer.Option("--user", help="Account ID from `users list`. Defaults to the owner."),
    ] = None,
) -> None:
    """Track real products from the tested stores, reading their live prices.

    Safe to run again: products already tracked are skipped."""
    sessions = _sessions()
    if user is None:
        user_id = _owner(sessions).id
    else:
        try:
            with sessions() as session:
                user_id = UserRepository(session).get(user).id
        except UserNotFoundError as exc:
            _fail(str(exc))
    with console.status("Reading the stores' product pages..."):
        results = asyncio.run(_seed(sessions, user_id))
    for result in results:
        _print_seed_result(result)
    added = sum(1 for r in results if r.added)
    console.print(f"{added} added, {sum(1 for r in results if r.problem)} failed.")


async def _seed(sessions: sessionmaker[Session], user_id: int) -> list[SeedResult]:
    async with PageFetcher.from_settings(get_settings()) as fetcher:
        return await seed_real_products(sessions, fetcher, user_id=user_id)


def _print_seed_result(result: SeedResult) -> None:
    store = escape(result.product.store)
    if result.added:
        price = ""
        if result.added.extracted:
            extracted = result.added.extracted
            price = f" at {format_money(extracted.price, extracted.currency)}"
        name = escape(result.added.name)
        console.print(f"[green]Tracking #{result.added.id}[/green] {name}{price} ({store})")
    elif result.already_tracked:
        console.print(f"[dim]Already tracked:[/dim] {store}")
    else:
        console.print(f"[yellow]Skipped {store}:[/yellow] {escape(result.problem or '')}")


@app.command()
def dashboard(
    port: Annotated[int, typer.Option(help="Local port for the dashboard.")] = 8501,
    host: Annotated[
        str,
        typer.Option(
            help="Address to listen on. The default only allows this computer. Without "
            "Telegram configured the dashboard has no sign-in, so 0.0.0.0 would show your "
            "products to everyone on the network.",
        ),
    ] = "127.0.0.1",
) -> None:
    """Serve the price dashboard; open it at PM_DASHBOARD_URL."""
    if any(importlib.util.find_spec(name) is None for name in ("fastapi", "uvicorn", "authlib")):
        _fail('The dashboard needs extra packages: python -m pip install -e ".[dashboard]"')
    import uvicorn

    from price_monitor.web.app import create_app
    from price_monitor.web.auth import sign_in_problem

    settings = get_settings()
    problem = sign_in_problem(settings)
    if problem:
        _fail(problem)
    try:
        web_app = create_app(settings)
    except SchemaOutdatedError as exc:
        _fail(str(exc))
    # Page addresses can hold one-time tokens (/login links): the access log shows paths only.
    logging.getLogger("uvicorn.access").addFilter(_hide_query_strings)
    providers = ", ".join(settings.sign_in_providers()) or "none"
    console.print(f"Dashboard on {escape(settings.dashboard_url)} (sign-in providers: {providers})")
    # log_config=None keeps this CLI's log format instead of Uvicorn's own.
    uvicorn.run(web_app, host=host, port=port, log_config=None, server_header=False)


@app.command("browser-service")
def browser_service(
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8502,
    host: Annotated[
        str,
        typer.Option(
            help="Address to listen on. Any other than this computer's needs "
            "PM_BROWSER_SERVICE_TOKEN and HTTPS (--ssl-certfile, --ssl-keyfile), since whoever "
            "reaches it can have pages rendered.",
        ),
    ] = "127.0.0.1",
    socket_path: Annotated[
        str | None,
        typer.Option(
            "--socket",
            help="Listen on this Unix socket instead of a port (Docker Compose does). Needs "
            "PM_BROWSER_SERVICE_TOKEN: any local user may open the socket.",
        ),
    ] = None,
    ssl_certfile: Annotated[
        Path | None,
        typer.Option(help="Serve HTTPS with this certificate (PEM); clients use https://."),
    ] = None,
    ssl_keyfile: Annotated[
        Path | None, typer.Option(help="The private key (PEM) of --ssl-certfile.")
    ] = None,
) -> None:
    """Render pages in headless Chromium for the monitor and the dashboard
    (PM_BROWSER_SERVICE_URL), apart from the database and every secret."""
    if any(importlib.util.find_spec(name) is None for name in ("starlette", "uvicorn")):
        _fail('The browser service needs extra packages: python -m pip install -e ".[dashboard]"')
    settings = get_settings()
    problem = _browser_service_problem(
        host=host,
        socket_path=socket_path,
        ssl_certfile=ssl_certfile,
        ssl_keyfile=ssl_keyfile,
        has_token=settings.browser_service_token is not None,
    )
    if problem is not None:
        _fail(problem)
    https = ssl_certfile is not None
    from price_monitor.scraping.browser import INSTALL_HINT, playwright_installed

    if not playwright_installed():
        # Kept running (no restart loop in Docker): each render then says how to install it.
        console.print(f"[yellow]Without the browser every render fails. Install it: {INSTALL_HINT}")
    if settings.allow_private_addresses:
        console.print(
            "[yellow]PM_ALLOW_PRIVATE_ADDRESSES is on: the pages rendered here can reach your "
            "local network and this computer's services, not only public websites."
        )
    import uvicorn

    from price_monitor.scraping.browser_service import create_browser_app

    scheme = "https" if https else "http"
    address = (
        f"{UNIX_SOCKET_SCHEME}{socket_path}"
        if socket_path is not None
        else f"{scheme}://{host}:{port}"
    )
    console.print(f"Browser service on {escape(address)}")
    uvicorn.run(
        create_browser_app(settings),
        host=host,
        port=port,
        uds=socket_path,
        ssl_certfile=ssl_certfile,
        ssl_keyfile=ssl_keyfile,
        log_config=None,
        server_header=False,
        access_log=False,  # every request is a POST /render; the store URLs stay out of logs
    )


def _browser_service_problem(
    *,
    host: str,
    socket_path: str | None,
    ssl_certfile: Path | None,
    ssl_keyfile: Path | None,
    has_token: bool,
) -> str | None:
    """Why the browser service must not start with these options, or None when it may.
    Whoever reaches it can have pages rendered: only this computer may skip the token, and
    the token never crosses a network in clear."""
    if (ssl_certfile is None) != (ssl_keyfile is None):
        return "--ssl-certfile and --ssl-keyfile go together."
    https = ssl_certfile is not None
    if socket_path is not None:
        if sys.platform == "win32":
            return "Windows can't serve a Unix socket: use --host and --port instead."
        if https:
            return "A Unix socket never leaves this computer: --ssl-certfile is only for --host."
        # uvicorn makes the socket file writable by everyone: only the token keeps others out.
        return None if has_token else _token_required_message(socket_path)
    if host in LOOPBACK_HOSTS:
        return None
    if not has_token:
        return _token_required_message(host)
    if not https:
        return (
            f"Serve HTTPS to listen on {host} (--ssl-certfile and --ssl-keyfile): over plain "
            "HTTP the token would cross the network in clear."
        )
    return None


def _token_required_message(where: str) -> str:
    return (
        f"Set PM_BROWSER_SERVICE_TOKEN (here and in its clients) to listen on {where}: "
        "anyone who reaches the service could have it render pages."
    )


def _hide_query_strings(record: logging.LogRecord) -> bool:
    args = record.args
    if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
        record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
    return True


@db_app.command("backup")
def db_backup() -> None:
    """Back up the database now into PM_BACKUP_DIR (SQLite copy, or pg_dump for PostgreSQL)."""
    settings = get_settings()
    directory = Path(settings.backup_dir or "backups")
    try:
        path = back_up(settings.database_url, directory, keep=settings.backup_keep, now=utcnow())
    except BackupError as exc:
        _fail(str(exc))
    with _sessions().begin() as session:
        StatusRepository(session).set(BACKUP, utcnow())
    console.print(f"[green]Backup written to {escape(str(path))}[/green]")


@db_app.command("upgrade")
def db_upgrade(
    revision: Annotated[str, typer.Argument(help="Target revision.")] = "head",
) -> None:
    """Create or upgrade the database schema. Safe to run more than once."""
    database_url = get_settings().database_url
    with console.status("Upgrading the database schema..."):
        upgrade_database(database_url, revision)
    console.print(f"[green]Database schema is at {_schema_status(database_url).current}.[/green]")


@db_app.command("status")
def db_status() -> None:
    """Show the schema revision of the database and the one this version needs."""
    database_url = get_settings().database_url
    status = _schema_status(database_url)
    console.print(
        f"Database: {escape(make_url(database_url).render_as_string(hide_password=True))}"
    )
    console.print(f"Current revision: {status.current or 'none'}")
    console.print(f"Required revision: {status.head}")
    if status.up_to_date:
        console.print("[green]Up to date.[/green]")
    elif status.unversioned_tables:
        console.print("[yellow]Created before migrations; `db upgrade` will adopt it.[/yellow]")
    else:
        console.print("[yellow]Outdated. Run: price-monitor db upgrade[/yellow]")


@users_app.command("list")
def users_list() -> None:
    """Everyone with an account, with how many products they track."""
    sessions = _sessions()
    _owner(sessions)
    with sessions() as session:
        users = UserRepository(session)
        counts = users.product_counts()
        rows = [
            (
                user.id,
                user.name,
                user.email,
                user.telegram_chat_id,
                user.is_admin,
                user.is_pending,
                user.is_blocked,
            )
            for user in users.list_users()
        ]
    table = Table("ID", "Name", "Google", "Telegram chat", "Products", "Role")
    for user_id, name, email, chat_id, is_admin, is_pending, is_blocked in rows:
        role = "[red]blocked[/red]" if is_blocked else ("admin" if is_admin else "user")
        if is_pending and not is_blocked:
            role = "[yellow]waiting for approval[/yellow]"
        table.add_row(
            str(user_id),
            escape(name),
            escape(email or "-"),
            chat_id or "-",
            str(counts.get(user_id, 0)),
            role,
        )
    console.print(table)


@users_app.command("invite")
def users_invite() -> None:
    """Create a one-time link someone opens in Telegram to get an account."""
    settings = get_settings()
    if not settings.telegram_enabled:
        _fail("Invites need the Telegram bot: set PM_TELEGRAM_BOT_TOKEN and PM_TELEGRAM_CHAT_ID.")
    sessions = _sessions()
    code = accounts.create_invite(sessions, _owner(sessions))
    username = settings.telegram_bot_username or asyncio.run(
        fetch_bot_username(settings.telegram_bot_token or "")
    )
    link = accounts.invite_link(username, code)
    console.print(f"Valid once, for {accounts.INVITE_LIFETIME.days} days:")
    console.print(link, soft_wrap=True)


@users_app.command("block")
def users_block(user_id: Annotated[int, typer.Argument(help="User ID from `users list`.")]) -> None:
    """Stop a user's alerts, commands and dashboard sessions; their data is kept."""
    try:
        blocked = accounts.set_blocked(_sessions(), user_id, blocked=True)
    except UserNotFoundError as exc:
        _fail(str(exc))
    console.print(f"Blocked #{blocked.id} {escape(blocked.name)}.")


@users_app.command("unblock")
def users_unblock(
    user_id: Annotated[int, typer.Argument(help="User ID from `users list`.")],
) -> None:
    """Let a blocked user use the bot and the dashboard again."""
    try:
        unblocked = accounts.set_blocked(_sessions(), user_id, blocked=False)
    except UserNotFoundError as exc:
        _fail(str(exc))
    console.print(f"Unblocked #{unblocked.id} {escape(unblocked.name)}.")


@app.command("test-alert")
def test_alert() -> None:
    """Send a test message to check the Telegram setup."""
    settings = get_settings()
    try:
        asyncio.run(build_notifier(settings).send("✅ <b>Price Monitor</b> is connected."))
    except NotificationError as exc:
        _fail(str(exc))
    where = "Telegram" if settings.telegram_enabled else "the console (Telegram not configured)"
    console.print(f"[green]Test alert sent to {where}.[/green]")


async def _add_product(**options) -> AddedProduct:
    session_factory = _sessions()
    owner = _owner(session_factory)
    async with PageFetcher.from_settings(get_settings()) as fetcher:
        return await add_product(session_factory, fetcher, user_id=owner.id, **options)


async def _check_once(product_id: int | None) -> list[CheckResult]:
    settings = get_settings()
    async with PageFetcher.from_settings(settings) as fetcher:
        checker = PriceChecker.from_settings(settings, _sessions(), fetcher)
        if product_id is not None:
            return [await checker.check_one(product_id)]
        return await checker.check_all()


def _sessions() -> sessionmaker[Session]:
    settings = get_settings()
    try:
        sessions = create_session_factory(settings.database_url, auto_migrate=settings.auto_migrate)
    except SchemaOutdatedError as exc:
        _fail(str(exc))
    # Its connections are closed when the command ends, not left to the garbage collector.
    atexit.register(sessions.kw["bind"].dispose)
    return sessions


def _owner(sessions: sessionmaker[Session]) -> Account:
    return accounts.ensure_owner(sessions, get_settings().telegram_chat_id)


def _schema_status(database_url: str) -> SchemaStatus:
    engine = create_engine(database_url)
    try:
        return schema_status(engine)
    finally:
        engine.dispose()


def _print_results(results: list[CheckResult]) -> None:
    if not results:
        console.print("No active products to check.")
        return
    table = Table("ID", "Product", "Price", "Result")
    for result in results:
        if result.error:
            outcome = f"[red]{escape(result.error)}[/red]"
        elif result.reasons:
            outcome = "[bold green]alert: " + ", ".join(result.reasons) + "[/bold green]"
        else:
            outcome = "no change worth alerting"
        price = format_money(result.price, result.currency) if result.price else "-"
        table.add_row(str(result.product_id), escape(result.product_name[:60]), price, outcome)
    console.print(table)


def _set_active(product_id: int, *, active: bool) -> None:
    sessions = _sessions()
    owner = _owner(sessions)
    try:
        products.set_active(sessions, user_id=owner.id, product_id=product_id, active=active)
    except ProductNotFoundError as exc:
        _fail(str(exc))
    console.print(f"#{product_id} {'resumed' if active else 'paused'}.")


def _fail(message: str) -> NoReturn:
    console.print(f"[red]{escape(message)}[/red]")
    raise typer.Exit(code=1)
