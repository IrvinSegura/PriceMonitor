"""Each visitor's preferences: language, theme, sidebar and their profile."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.responses import Response

from price_monitor.services import accounts
from price_monitor.services.products import InvalidInputError
from price_monitor.web import i18n, support
from price_monitor.web.i18n import gettext as _
from price_monitor.web.i18n import translate_error

router = APIRouter()


@router.get("/language/{code}")
def set_language(code: str, next: str = "/") -> Response:
    """The language switcher: remembers the choice for a year and goes back to the page."""
    if code not in i18n.LANGUAGES:
        raise HTTPException(404)
    response = support.redirect(_local_path(next))
    response.set_cookie(i18n.LANGUAGE_COOKIE, code, max_age=365 * 86400, samesite="lax")
    return response


@router.get("/theme/{choice}")
def set_theme(choice: str, next: str = "/") -> Response:
    """The light/dark switch: remembered for a year, like the language. Without it the
    pages follow the device."""
    if choice not in support.THEMES:
        raise HTTPException(404)
    response = support.redirect(_local_path(next))
    response.set_cookie(support.THEME_COOKIE, choice, max_age=365 * 86400, samesite="lax")
    return response


@router.get("/sidebar/{state}")
def set_sidebar(state: str, next: str = "/") -> Response:
    """Hides or shows the sidebar on large screens, remembered for a year. app.js does the
    same in place; this is the way without JavaScript."""
    if state not in ("hide", "show"):
        raise HTTPException(404)
    response = support.redirect(_local_path(next))
    if state == "hide":
        response.set_cookie(support.SIDEBAR_COOKIE, "hidden", max_age=365 * 86400, samesite="lax")
    else:
        response.delete_cookie(support.SIDEBAR_COOKIE)
    return response


def _local_path(next: str) -> str:
    # Only a path on this site: "//host" and "/\\host" would leave it.
    if not next.startswith("/") or next.startswith(("//", "/\\")):
        return "/"
    return next


@router.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request) -> Response:
    account = support.current_account(request)
    not_ready = support.not_ready_page(request, account)
    if not_ready is not None or account is None:
        return not_ready or support.redirect("/")
    settings = support.settings_of(request)
    main_admin = settings.telegram_enabled and accounts.is_main_admin(
        account, admin_email=settings.admin_email, owner_chat=settings.telegram_chat_id
    )
    return support.render(request, "profile.html", account, main_admin=main_admin)


@router.post("/profile")
def save_profile(
    request: Request, name: Annotated[str, Form()] = "", csrf: Annotated[str, Form()] = ""
) -> Response:
    account = support.editable_account(request, csrf)
    try:
        accounts.rename(support.sessions_of(request), account, name)
    except InvalidInputError as exc:
        problem = translate_error(exc)
        support.notify(request, problem, warning=problem)
    else:
        support.notify(request, _("Profile saved."))
    return support.redirect("/profile")
