"""The web dashboard (FastAPI). Start it with `python -m price_monitor dashboard`.

With the Telegram bot configured, people sign in with Google, Facebook or a one-time link the
bot sends on /login, and each one sees and edits only their own products. Someone new is
walked through connecting their Telegram chat, where alerts go. Without the bot, the dashboard
is a local, single-user page that acts as the owner, like the CLI.

Pages are rendered on the server (Jinja2) and work without JavaScript; a few lines of it only
notice when the bot has connected an account. Two cookies: the session ("pm_session", a random
token checked against the database, so /logout and blocking end it at once) and a small signed
one ("pm_state") for a sign-in in progress, form protection and notices.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import secrets
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import Response

from price_monitor.config import Settings, get_settings
from price_monitor.scraping.browser_service import page_wait_seconds
from price_monitor.scraping.fetcher import PageFetcher
from price_monitor.scraping.scraper import PageSource
from price_monitor.services.notifications import TelegramNotifier
from price_monitor.services.rate_limit import product_adds
from price_monitor.services.watchdog import watch_monitor
from price_monitor.storage.database import create_session_factory
from price_monitor.web import (
    admin_pages,
    i18n,
    preference_pages,
    product_pages,
    sign_in_pages,
    support,
    views,
)
from price_monitor.web.admin import mount_admin
from price_monitor.web.auth import OAuthSignIn, SignIn
from price_monitor.web.exports.photos import FetchPhotos, photo_fetcher
from price_monitor.web.i18n import gettext as _
from price_monitor.web.i18n import translate_error

_HERE = Path(__file__).parent
_EXPORTS_AT_ONCE = 2
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)


router = APIRouter()


def create_app(
    settings: Settings | None = None,
    *,
    sessions: sessionmaker[Session] | None = None,
    sign_in: SignIn | None = None,
    page_source: support.PageSourceFactory | None = None,
    send_telegram: support.SendTelegram | None = None,
    fetch_photos: FetchPhotos | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if sessions is None:
        sessions = create_session_factory(settings.database_url, auto_migrate=settings.auto_migrate)
    app = FastAPI(
        title="Price Monitor",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_watch_the_monitor,
    )
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.sign_in = sign_in or OAuthSignIn(settings)
    app.state.page_source = page_source or _SharedFetcher(settings)
    app.state.bot_username = settings.telegram_bot_username
    app.state.bot_username_failed_at = None
    app.state.send_telegram = send_telegram or _telegram_sender(settings)
    app.state.fetch_photos = fetch_photos or photo_fetcher(settings)
    # Reports hold every price of what they cover in memory while they are made: a few at a
    # time, however many admins press Download at once.
    app.state.exports = asyncio.Semaphore(_EXPORTS_AT_ONCE)
    # Each add reads a store's page, maybe in one of the shared browser pages: a few a minute
    # per person, so nobody keeps them all busy.
    app.state.add_limit = product_adds(settings.adds_per_minute)

    secret = (
        settings.auth_cookie_secret.get_secret_value()
        if settings.auth_cookie_secret
        else secrets.token_urlsafe(32)
    )
    # Link codes on the Telegram alerts page are derived from a nonce in the state cookie
    # with this key, so the cookie never holds a code (see support._link_code).
    app.state.link_code_key = hmac.new(secret.encode(), b"link-codes", hashlib.sha256).digest()
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie=support.STATE_COOKIE,
        max_age=settings.dashboard_session_days * 86400,
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    app.middleware("http")(_security_headers)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    # Added last, so it runs first: every page and error below it is in the visitor's language.
    app.add_middleware(i18n.LanguageMiddleware)
    app.mount("/static", StaticFiles(directory=_HERE / "static"), name="static")
    app.include_router(router)
    app.include_router(sign_in_pages.router)
    app.include_router(preference_pages.router)
    app.include_router(product_pages.router)
    # Before SQLAdmin's mount at /admin, so the dashboard's own admin pages answer first.
    app.include_router(admin_pages.router)

    # SQLAdmin (the advanced panel) is an app of its own, handed this app's state to look in.
    # Its forms carry no CSRF token, so it is left out where nothing else would stop another
    # site from posting them: without sign-in (local mode, where the owner is always "signed
    # in") and on a read-only dashboard, whose rule it would not follow.
    if settings.telegram_enabled and not settings.dashboard_read_only:
        mount_admin(
            app,
            sessions,
            secret=secret,
            current_account=lambda request: support.account_of(
                app.state.settings, sessions, request
            ),
        )
    return app


@contextlib.asynccontextmanager
async def _watch_the_monitor(app: FastAPI) -> AsyncIterator[None]:
    """While the dashboard runs, tells the admins in Telegram when the monitor stops."""
    settings: Settings = app.state.settings
    task = None
    if settings.telegram_enabled:
        task = asyncio.create_task(
            watch_monitor(app.state.sessions, settings, app.state.send_telegram),
            name="monitor-watchdog",
        )
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if isinstance(app.state.page_source, _SharedFetcher):
            await app.state.page_source.aclose()


class _SharedFetcher:
    """One fetcher for every product added on the dashboard, made on first use: its limits
    (downloads and browser pages at once, the pace per store) and its robots.txt cache then
    hold across everyone's requests, and one browser serves them all."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._fetcher: PageFetcher | None = None

    @contextlib.asynccontextmanager
    async def __call__(self) -> AsyncIterator[PageSource]:
        if self._fetcher is None:
            # Someone is waiting for the page: past the browser service's own wait, they are
            # told the browser is busy instead of watching the page load forever.
            self._fetcher = PageFetcher.from_settings(
                self._settings, render_wait_seconds=page_wait_seconds(self._settings)
            )
        yield self._fetcher

    async def aclose(self) -> None:
        if self._fetcher is not None:
            await self._fetcher.aclose()
            self._fetcher = None


def _telegram_sender(settings: Settings) -> support.SendTelegram:
    notifier = TelegramNotifier(settings.telegram_bot_token or "", chat_id="")

    async def send(chat_id: str, text: str, *, image: str | None = None) -> None:
        await notifier.send(text, chat_id=chat_id, image=image)

    return send


_ERROR_TITLES = {403: "Not allowed", 404: "Page not found", 405: "Not allowed"}


async def _http_error(request: Request, exc: Exception) -> Response:
    """Errors as pages, not JSON: people see them after posting a form."""
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    if exc.status_code == 303 and exc.headers:
        return support.redirect(exc.headers["Location"])
    detail = exc.detail if isinstance(exc.detail, str) else "Something went wrong."
    if exc.status_code == 404 and detail == "Not Found":
        detail = "There is nothing at this address."
    return support.render(
        request,
        "message.html",
        None,
        status_code=exc.status_code,
        title=_(_ERROR_TITLES.get(exc.status_code, "Something went wrong")),
        message=translate_error(detail),
    )


async def _security_headers(request: Request, call_next: Callable[..., Any]) -> Response:
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # Never send a page address (which may hold a /login token) to another site.
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if not views.is_sqladmin_path(request.url.path):  # SQLAdmin has inline scripts of its own
        response.headers.setdefault("Content-Security-Policy", _CONTENT_SECURITY_POLICY)
    return response


@router.api_route("/health", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def health() -> str:
    return "ok"
