"""Signing in to the dashboard (Google, Facebook or the bot's one-time links), signing out,
and connecting Telegram."""

from __future__ import annotations

import logging
from datetime import timedelta
from html import escape
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from price_monitor.config import PROVIDER_LABELS
from price_monitor.services import accounts
from price_monitor.services.accounts import Account, LinkError
from price_monitor.services.notifications import notify_chats
from price_monitor.services.watchdog import monitor_health
from price_monitor.storage.models import utcnow
from price_monitor.web import i18n, support
from price_monitor.web.auth import SignIn, SignInError
from price_monitor.web.i18n import gettext as _
from price_monitor.web.i18n import translate_error

logger = logging.getLogger(__name__)

router = APIRouter()


def _signed_in(request: Request, session_token: str, url: str = "/") -> RedirectResponse:
    settings = support.settings_of(request)
    response = support.redirect(url)
    response.set_cookie(
        support.SESSION_COOKIE,
        session_token,
        max_age=settings.dashboard_session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )
    return response


# Signing in


@router.post("/login-link")
def use_sign_in_link(
    request: Request,
    token: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    support.check_csrf(request, csrf)
    settings = support.settings_of(request)
    sessions = support.sessions_of(request)
    if not settings.telegram_enabled:
        raise HTTPException(404)
    started = accounts.start_session(
        sessions, token, lifetime=timedelta(days=settings.dashboard_session_days)
    )
    if started is None:
        return support.render(
            request,
            "sign_in.html",
            None,
            problem=_("That sign-in link was already used or has expired."),
        )
    old = request.cookies.get(support.SESSION_COOKIE)
    if old:
        accounts.end_session(sessions, old)
    back = support.take_return(request)  # before the state is cleared below
    request.session.clear()  # a fresh form token for the new session
    return _signed_in(request, started[0], back)


@router.get("/login/{provider}")
async def sign_in_with(request: Request, provider: str, link: bool = False) -> Response:
    sign_in: SignIn = request.app.state.sign_in
    settings = support.settings_of(request)
    if not settings.telegram_enabled or provider not in sign_in.providers:
        raise HTTPException(404)
    request.session["sign_in"] = {"provider": provider, "link": link}
    return await sign_in.start(request, provider, settings.redirect_uri)


@router.get("/oauth2callback")
async def sign_in_callback(request: Request) -> Response:
    settings = support.settings_of(request)
    sessions = support.sessions_of(request)
    sign_in: SignIn = request.app.state.sign_in
    pending = request.session.pop("sign_in", None)
    if not pending or pending.get("provider") not in sign_in.providers:
        return support.redirect("/")
    try:
        identity = await sign_in.finish(request, pending["provider"])
    except SignInError as exc:
        return await run_in_threadpool(
            support.render, request, "sign_in.html", None, problem=translate_error(exc)
        )

    current = await run_in_threadpool(support.current_account, request)
    if pending.get("link") and current is not None and settings.telegram_enabled:
        label = PROVIDER_LABELS.get(identity.provider, identity.provider)
        try:
            await run_in_threadpool(
                accounts.add_identity,
                sessions,
                current,
                provider=identity.provider,
                subject=identity.subject,
                email=identity.email,
            )
        except LinkError as exc:
            problem = translate_error(exc)
            support.notify(request, problem, warning=problem)
        else:
            support.notify(request, _("You can now sign in with {provider}.", provider=label))
        return support.redirect("/")

    is_new = (
        await run_in_threadpool(
            accounts.account_for_identity, sessions, identity.provider, identity.subject
        )
        is None
    )
    account = await run_in_threadpool(
        accounts.sign_in_with_identity,
        sessions,
        provider=identity.provider,
        subject=identity.subject,
        email=identity.email,
        name=identity.name,
        registration=settings.registration,
        admin_email=settings.admin_email,
    )
    if account.is_blocked:
        return await run_in_threadpool(
            support.not_ready_page, request, account
        ) or support.redirect("/")
    old = request.cookies.get(support.SESSION_COOKIE)
    if old:
        await run_in_threadpool(accounts.end_session, sessions, old)
    back = support.take_return(request)  # before the state is cleared below
    request.session.clear()  # a fresh form token for the new session
    token = await run_in_threadpool(
        accounts.open_session,
        sessions,
        account,
        lifetime=timedelta(days=settings.dashboard_session_days),
    )
    response = _signed_in(request, token, back)
    if is_new and account.is_pending:
        # Sent after the redirect, so a slow Telegram never holds up the sign-in.
        response.background = BackgroundTask(_ask_admins_to_approve, request, account)
    return response


async def _ask_admins_to_approve(request: Request, account: Account) -> None:
    """Tells the admins in Telegram about a sign-up waiting for them, like the bot does for
    one made there. The new account may never connect Telegram, so it can't wait for that."""
    settings = support.settings_of(request)
    send: support.SendTelegram = request.app.state.send_telegram
    who = escape(account.name) + (f" ({escape(account.email)})" if account.email else "")
    with i18n.use_language(settings.bot_language):
        text = _(
            "🆕 <b>Sign-up request</b>: #{id} {who}\n"
            "Let them in with /approve {id} or turn it down with /reject {id}.",
            id=account.id,
            who=who,
        )
    await notify_chats(
        send,
        await run_in_threadpool(accounts.admin_chats, support.sessions_of(request)),
        text,
        about="a sign-up",
    )


@router.post("/logout")
def logout(request: Request, csrf: Annotated[str, Form()] = "") -> Response:
    support.check_csrf(request, csrf)
    token = request.cookies.get(support.SESSION_COOKIE)
    if token:
        accounts.end_session(support.sessions_of(request), token)
    request.session.clear()
    response = support.redirect("/")
    response.delete_cookie(support.SESSION_COOKIE)
    return response


@router.get("/sign-in-status")
def sign_in_status(request: Request) -> JSONResponse:
    """What the approval and Telegram pages poll, to move on once the bot has answered."""
    account = support.current_account(request)
    return JSONResponse(
        {
            "stage": support.stage_of(support.settings_of(request), account),
            "telegram": account is not None and account.chat_id is not None,
        },
        headers={"Cache-Control": "no-store"},
    )


# Telegram alerts


@router.get("/telegram", response_class=HTMLResponse)
async def telegram_page(request: Request) -> Response:
    """Where people connect Telegram, whenever they like, and check that alerts arrive."""
    settings = support.settings_of(request)
    if not settings.telegram_enabled:
        raise HTTPException(404)
    account = await run_in_threadpool(support.current_account, request)
    # Also while waiting for approval: the bot then tells them when they're let in.
    if account is None or support.stage_of(settings, account) not in ("ready", "waiting"):
        return await run_in_threadpool(
            support.not_ready_page, request, account
        ) or support.redirect("/")
    # The bot answers from the monitor's process: while that is stopped, nobody answers the
    # link, so the page says so instead of waiting for nothing.
    health = await run_in_threadpool(
        monitor_health, support.sessions_of(request), settings, now=utcnow()
    )
    context: dict[str, Any] = {"bot_down": health.last_round is None or health.stale}
    if account.chat_id is None:
        context.update(await support.connect_context(request, account))
    else:
        context["bot"] = await support.bot_username(request)
    return await run_in_threadpool(support.render, request, "telegram.html", account, **context)


@router.post("/telegram/test")
async def send_test_message(request: Request, csrf: Annotated[str, Form()] = "") -> Response:
    support.check_csrf(request, csrf)
    account = await run_in_threadpool(support.ready_account, request)
    if not support.settings_of(request).telegram_enabled or account.chat_id is None:
        return support.redirect("/telegram")
    send: support.SendTelegram = request.app.state.send_telegram
    try:
        await send(
            account.chat_id,
            _("✅ Test from Price Monitor: your price alerts arrive in this chat."),
        )
    except Exception:  # Telegram down, or the bot blocked in that chat
        logger.warning("Could not send a test message to user #%s", account.id, exc_info=True)
        problem = _(
            "Telegram did not take the message. If you blocked the bot, unblock it in "
            "Telegram and try again."
        )
        support.notify(request, problem, warning=problem)
    else:
        support.notify(request, _("Test message sent. Check your chat with the bot."))
    return support.redirect("/telegram")
