"""What every dashboard page shares: who is looking and how far along they are, rendering a
page in the shared layout, notices, form tokens, and the page someone sees instead of the
dashboard until they can use it (sign-in, connecting Telegram, waiting for approval).

The routes in `app` and `admin_pages` build on these.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import segno
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from price_monitor.config import PROVIDER_LABELS, Settings
from price_monitor.scraping.scraper import PageSource
from price_monitor.services import accounts
from price_monitor.services.accounts import Account
from price_monitor.services.watchdog import monitor_health
from price_monitor.storage.models import User, utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.telegram.api import fetch_bot_username
from price_monitor.web import i18n, views
from price_monitor.web.charts import sparkline
from price_monitor.web.i18n import gettext as _

SESSION_COOKIE = "pm_session"
STATE_COOKIE = "pm_state"
THEME_COOKIE = "pm_theme"
THEMES = ("light", "dark")
# Set while the sidebar is hidden on large screens (the button at its top).
SIDEBAR_COOKIE = "pm_sidebar"
_TELEGRAM_APPS = "https://telegram.org/apps"
# A failed getMe is tried again after this long, not on every page view.
_BOT_USERNAME_RETRY_SECONDS = 60.0


# Opens the downloader that reads the products people add.
PageSourceFactory = Callable[[], AbstractAsyncContextManager[PageSource]]


class SendTelegram(Protocol):
    """Sends a Telegram message (chat id, HTML text), with the product photo when there is
    one; raises when Telegram does not take it."""

    async def __call__(self, chat_id: str, text: str, *, image: str | None = None) -> None: ...


def _asset_version() -> str:
    """A hash of the stylesheet and script, added to their addresses: browsers keep them, so
    after an update they would otherwise run the old script with the new pages."""
    static = Path(__file__).parent / "static"
    digest = hashlib.sha256()
    for name in ("style.css", "app.js"):
        digest.update((static / name).read_bytes())
    return digest.hexdigest()[:10]


templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals.update(
    asset_version=_asset_version(),
    money=views.money,
    versus_usual=views.versus_usual,
    verdict_label=views.verdict_label,
    verdict_text=views.verdict_text,
    verdicts=views.VERDICTS,
    status=views.status,
    delivery=views.delivery,
    reasons=views.reasons,
    verdict_badge=views.verdict_badge,
    status_badge=views.status_badge,
    change_kind=views.change_kind,
    host=views.host,
    initials=views.initials,
    sparkline=sparkline,
    periods=views.PERIODS,
    provider_labels=PROVIDER_LABELS,
    admin_sections=views.ADMIN_SECTIONS,
    languages=i18n.LANGUAGES,
    current_language=i18n.current_language,
    _=i18n.gettext,
    ngettext=i18n.ngettext,
)


# Who is looking


def settings_of(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def sessions_of(request: Request) -> sessionmaker[Session]:
    sessions: sessionmaker[Session] = request.app.state.sessions
    return sessions


def current_account(request: Request) -> Account | None:
    """The signed-in account; the owner when there is no bot to sign in with."""
    return account_of(settings_of(request), sessions_of(request), request)


def account_of(
    settings: Settings, sessions: sessionmaker[Session], request: Request
) -> Account | None:
    if not settings.telegram_enabled:
        return accounts.ensure_owner(sessions, settings.telegram_chat_id)
    token = request.cookies.get(SESSION_COOKIE)
    return accounts.account_for_session(sessions, token) if token else None


def stage_of(settings: Settings, account: Account | None) -> str:
    """Where someone is: sign-in, blocked, waiting (approval) or ready. Telegram is not a
    step: it is connected whenever they like, from the Telegram alerts page."""
    if account is None:
        return "sign-in"
    if account.is_blocked:
        return "blocked"
    if account.is_pending:
        return "waiting"
    return "ready"


def render(
    request: Request,
    template: str,
    account: Account | None,
    *,
    status_code: int = 200,
    **context: Any,
) -> HTMLResponse:
    settings = settings_of(request)
    providers = list(request.app.state.sign_in.providers) if settings.telegram_enabled else []
    stage = stage_of(settings, account)
    # The sidebar lists every product of the account on each page of the app.
    nav_products: list[tuple[int, str, bool]] = []
    # Admins see how many sign-ups wait for them next to the Users sub-tab.
    pending_users = 0
    # And whether the monitor stopped or the backups fail, which only they can fix.
    system_warnings: list[str] = []
    if account is not None and stage == "ready":
        with sessions_of(request)() as session:
            nav_products = [
                (s.product_id, s.product.name, s.is_active)
                for s in ProductRepository(session).subscriptions_of(account.id)
            ]
            if account.is_admin and settings.telegram_enabled:
                pending_users = (
                    session.scalar(
                        select(func.count())
                        .select_from(User)
                        .where(User.is_pending.is_(True), User.is_blocked.is_(False))
                    )
                    or 0
                )
    if account is not None and stage == "ready" and account.is_admin:
        system_warnings = _system_warnings(request, settings)
    response = templates.TemplateResponse(
        request,
        template,
        {
            "account": account,
            "settings": settings,
            "providers": providers,
            "editable": not settings.dashboard_read_only,
            "csrf": csrf_token(request),
            "notice": request.session.pop("notice", None),
            "stage": stage,
            "nav_products": nav_products,
            "pending_users": pending_users,
            "system_warnings": system_warnings,
            "theme": theme_of(request),
            "sidebar_hidden": request.cookies.get(SIDEBAR_COOKIE) == "hidden",
            **context,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def theme_of(request: Request) -> str | None:
    """The theme picked in the account menu; None follows the device."""
    theme = request.cookies.get(THEME_COOKIE)
    return theme if theme in THEMES else None


def _system_warnings(request: Request, settings: Settings) -> list[str]:
    health = monitor_health(sessions_of(request), settings, now=utcnow())
    warnings = []
    if health.stale and health.last_round is not None:
        warnings.append(
            _(
                "The price monitor stopped: its last round of checks was at {when} UTC. No "
                "prices are checked and no alerts are sent until you restart it.",
                when=f"{health.last_round:%Y-%m-%d %H:%M}",
            )
        )
    if health.backup_overdue and health.last_backup is None:
        warnings.append(
            _(
                "The database backups are failing: none has been made yet. The monitor's log "
                "says why."
            )
        )
    elif health.backup_overdue:
        warnings.append(
            _(
                "The database backups are failing: the last one is from {when}. The "
                "monitor's log says why.",
                when=f"{health.last_backup:%Y-%m-%d %H:%M} UTC",
            )
        )
    return warnings


def notify(request: Request, message: str, *, warning: str | None = None) -> None:
    request.session["notice"] = {"message": message, "warning": warning}


def csrf_token(request: Request) -> str:
    token: str = request.session.setdefault("csrf", secrets.token_urlsafe(24))
    return token


def check_csrf(request: Request, token: str) -> None:
    """Forms carry a token from the signed state cookie, so another site can't post them."""
    expected = request.session.get("csrf")
    if not expected or not secrets.compare_digest(token, expected):
        raise HTTPException(403, "This form expired. Reload the page and try again.")


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# A page asked for before signing in opens right after it: the add form filled in by the
# "Add to Price Monitor" bookmark, or a product page linked from somewhere else. Kept a short
# while, so an old visit doesn't decide where a sign-in days later lands.
_RETURN_TO = "return_to"
_RETURN_TO_SECONDS = 15 * 60


def remember_return(request: Request) -> None:
    if request.method == "GET" and request.url.path != "/":
        query = f"?{request.url.query}" if request.url.query else ""
        request.session[_RETURN_TO] = [f"{request.url.path}{query}"[:2100], time.time()]


def take_return(request: Request) -> str:
    """Where to go after signing in: the page remembered by `remember_return`, or home."""
    saved = request.session.pop(_RETURN_TO, None)
    if not saved or time.time() - saved[1] > _RETURN_TO_SECONDS:
        return "/"
    path: str = saved[0]
    # Only a path on this site: "//host" and "/\host" would leave it.
    if not path.startswith("/") or path.startswith(("//", "/\\")):
        return "/"
    return path


def not_ready_page(request: Request, account: Account | None) -> Response | None:
    """The page someone sees instead of the dashboard when they can't use it yet. It reads
    the database: `async` routes call it through `run_in_threadpool`."""
    stage = stage_of(settings_of(request), account)
    if stage == "sign-in":
        remember_return(request)
        return render(request, "sign_in.html", account)
    if stage == "blocked":
        return render(
            request,
            "message.html",
            account,
            title=_("Account blocked"),
            status_code=403,
            message=_("This account can't use Price Monitor. Ask an admin if that's a mistake."),
        )
    if stage == "waiting":
        return render(request, "waiting.html", account)
    return None


def ready_account(request: Request) -> Account:
    """For form posts: the account, if it can use the dashboard; otherwise back to the start."""
    account = current_account(request)
    if account is None or stage_of(settings_of(request), account) != "ready":
        raise HTTPException(303, headers={"Location": "/"})
    return account


def editable_account(request: Request, csrf: str) -> Account:
    check_csrf(request, csrf)
    if settings_of(request).dashboard_read_only:
        raise HTTPException(403, "This dashboard is read-only.")
    return ready_account(request)


# Connecting Telegram


async def connect_context(request: Request, account: Account) -> dict[str, Any]:
    """What the Telegram alerts page shows to connect a chat: the bot's link with a fresh
    code, the same link for Telegram Web and as a QR code, and the message to send by hand."""
    code = await run_in_threadpool(_link_code, request, account)
    username = await bot_username(request)
    link = f"https://t.me/{username}?start={code}" if username else None
    # t.me only offers the installed app; Telegram Web opens the same link from this address.
    web_link = (
        "https://web.telegram.org/k/#?tgaddr="
        + quote(f"tg://resolve?domain={username}&start={code}", safe="")
        if username
        else None
    )
    qr = None
    if link:
        svg = segno.make(link, error="m").svg_inline(scale=5, border=2, dark="#000", light="#fff")
        qr = Markup(svg)  # noqa: S704 - segno's own markup of a link we built
    return {
        "link": link,
        "web_link": web_link,
        "bot": username,
        "command": f"/start {code}",
        "qr": qr,
        "telegram_apps": _TELEGRAM_APPS,
        "minutes": int(accounts.LINK_CODE_LIFETIME.total_seconds() // 60),
    }


def _link_code(request: Request, account: Account) -> str:
    """The code on show, kept across reloads and made again shortly before it expires. The
    state cookie is signed, not encrypted: it holds a nonce, and the code is derived from it
    with a key that never leaves the server."""
    key: bytes = request.app.state.link_code_key
    saved = request.session.get("link_code")
    fresh_for = accounts.LINK_CODE_LIFETIME.total_seconds() - 300
    if (
        isinstance(saved, dict)
        and saved.get("account") == account.id
        and isinstance(saved.get("nonce"), str)
        and time.time() - saved.get("at", 0) <= fresh_for
    ):
        return accounts.LINK_CODE_PREFIX + accounts.derive_link_secret(
            key, account.id, saved["nonce"]
        )
    nonce = secrets.token_urlsafe(16)
    secret = accounts.derive_link_secret(key, account.id, nonce)
    code = accounts.create_link_code(sessions_of(request), account, secret=secret)
    request.session["link_code"] = {"account": account.id, "nonce": nonce, "at": time.time()}
    return code


async def bot_username(request: Request) -> str | None:
    state = request.app.state
    if state.bot_username:
        username: str = state.bot_username.lstrip("@")
        return username
    failed_at = state.bot_username_failed_at
    if failed_at is not None and time.monotonic() - failed_at < _BOT_USERNAME_RETRY_SECONDS:
        return None
    state.bot_username = await fetch_bot_username(settings_of(request).telegram_bot_token or "")
    state.bot_username_failed_at = None if state.bot_username else time.monotonic()
    return state.bot_username
