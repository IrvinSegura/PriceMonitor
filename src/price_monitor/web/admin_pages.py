"""The admin sections inside the dashboard: users, products, subscriptions, alerts and invites,
each a sub-tab of "Admin" in the sidebar, in the dashboard's own layout and language.

They cover the everyday jobs (approving, blocking, inviting, making and editing accounts) and
the downloadable reports. Raw edits of any record stay in SQLAdmin, mounted at /admin as well.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from price_monitor.core.money import from_cents
from price_monitor.services import accounts
from price_monitor.storage.models import Alert, Invite, Product, Subscription, User, utcnow
from price_monitor.storage.users import UserNotFoundError, UserRepository
from price_monitor.web import i18n, support, views
from price_monitor.web.exports import excel, pdf
from price_monitor.web.exports.data import (
    ProductLine,
    SubscriptionsReport,
    UserReport,
    subscriptions_report,
    user_report,
)
from price_monitor.web.exports.photos import photo_sources
from price_monitor.web.exports.text import file_stamp
from price_monitor.web.i18n import gettext as _
from price_monitor.web.i18n import translate_error

router = APIRouter(prefix="/admin")
logger = logging.getLogger(__name__)

# Long tables show the newest rows only; the advanced panel pages through all of them.
_MAX_ROWS = 500


def _admin_or_page(request: Request) -> Response | accounts.Account:
    """The signed-in admin, or the page to show instead. It reads the database: the pages
    are plain `def` routes, run in a worker thread, and the `async` downloads call it through
    `run_in_threadpool`."""
    if not support.settings_of(request).telegram_enabled:
        raise HTTPException(404)  # one local user: there is nobody to manage
    account = support.current_account(request)
    not_ready = support.not_ready_page(request, account)
    if not_ready is not None:
        return not_ready
    if account is None or not account.is_admin:
        raise HTTPException(403, "Only admins can open this page.")
    return account


def _admin_post(request: Request, csrf: str) -> accounts.Account:
    """The rules of every form (token, read-only, a ready account), for admins only."""
    if not support.settings_of(request).telegram_enabled:
        raise HTTPException(404)
    account = support.editable_account(request, csrf)
    if not account.is_admin:
        raise HTTPException(403, "Only admins can open this page.")
    return account


def _page(
    request: Request,
    account: accounts.Account,
    section: str,
    *,
    status_code: int = 200,
    template: str | None = None,
    **context: Any,
) -> Response:
    """One admin section, from its own template under templates/admin/."""
    current = next(each for each in views.ADMIN_SECTIONS if each.slug == section)
    return support.render(
        request,
        f"admin/{template or section}.html",
        account,
        status_code=status_code,
        current=current,
        **context,
    )


def _when(moment: datetime | None) -> str:
    return "-" if moment is None else f"{moment:%Y-%m-%d %H:%M}"


def _total(session: Session, model: type[Any]) -> int:
    """How many rows there are in all, to say when a table shows only the newest."""
    return session.scalar(select(func.count()).select_from(model)) or 0


def _money(cents: int | None) -> str:
    return views.money(None if cents is None else from_cents(cents))


# Users


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    with support.sessions_of(request)() as session:
        repository = UserRepository(session)
        counts = repository.product_counts()
        rows = [
            {
                "id": user.id,
                "name": user.name,
                "email": user.email,
                "provider": user.oidc_provider,
                "telegram": user.telegram_chat_id is not None,
                "is_admin": user.is_admin,
                "is_main_admin": accounts.is_main_admin(
                    accounts.Account.from_user(user), **_main_admin_rule(request)
                ),
                "is_pending": user.is_pending,
                "is_blocked": user.is_blocked,
                "products": counts.get(user.id, 0),
                "created": _when(user.created_at),
            }
            for user in repository.list_users(newest=_MAX_ROWS)
        ]
        total = repository.count_users()
    can_change_roles = accounts.is_main_admin(account, **_main_admin_rule(request))
    return _page(
        request, account, "users", users=rows, can_change_roles=can_change_roles, total=total
    )


@router.get("/users/new", response_class=HTMLResponse)
def new_user_page(request: Request) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    return _page(request, account, "users", template="user_new", form={"name": "", "email": ""})


@router.post("/users/new", response_class=HTMLResponse)
def create_user(
    request: Request,
    name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = _admin_post(request, csrf)
    sessions = support.sessions_of(request)
    try:
        created = accounts.create_user(sessions, name=name, email=email)
    except accounts.InvalidInputError as exc:
        return _page(
            request,
            account,
            "users",
            template="user_new",
            status_code=400,
            form={"name": name, "email": email},
            problem=translate_error(exc),
        )
    logger.info("Admin #%d created user #%d", account.id, created.id)
    # Shown once, in this response: the link never sits in a cookie or a log.
    link = accounts.create_welcome_link(
        sessions, created, support.settings_of(request).dashboard_url
    )
    return _user_page(request, account, created.id, welcome_link=link, created=True)


@router.get("/users/{user_id}", response_class=HTMLResponse)
def user_page(request: Request, user_id: int) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    return _user_page(request, account, user_id)


def _user_page(
    request: Request,
    account: accounts.Account,
    user_id: int,
    *,
    welcome_link: str | None = None,
    created: bool = False,
    status_code: int = 200,
    problem: str | None = None,
) -> Response:
    settings = support.settings_of(request)
    try:
        report = user_report(
            support.sessions_of(request),
            user_id,
            now=utcnow(),
            rules=settings.insight_rules(),
            full=False,  # the reports have the history and alerts; the page shows neither
        )
    except UserNotFoundError:
        raise HTTPException(404) from None
    person = report.person
    target = accounts.find_account(support.sessions_of(request), user_id)
    if target is None:
        raise HTTPException(404)
    rule = _main_admin_rule(request)
    is_main = accounts.is_main_admin(target, **rule)
    can_edit = (
        person.id == account.id or not person.is_admin or accounts.is_main_admin(account, **rule)
    )
    return _page(
        request,
        account,
        "users",
        template="user",
        status_code=status_code,
        report=report,
        person=person,
        is_main_admin=is_main,
        can_edit=can_edit,
        welcome_link=welcome_link,
        welcome_days=accounts.WELCOME_LINK_LIFETIME.days,
        created=created,
        problem=problem,
        badges=views.VERDICT_BADGES,
    )


@router.post("/users/{user_id}", response_class=HTMLResponse)
def edit_user(
    request: Request,
    user_id: int,
    name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = _admin_post(request, csrf)
    try:
        accounts.edit_user(
            support.sessions_of(request),
            account,
            user_id,
            name=name,
            email=email,
            **_main_admin_rule(request),
        )
    except UserNotFoundError:
        raise HTTPException(404) from None
    except accounts.InvalidInputError as exc:
        return _user_page(request, account, user_id, status_code=400, problem=translate_error(exc))
    except accounts.RoleError as exc:  # allowed to see the page, not to make this change
        return _user_page(request, account, user_id, status_code=403, problem=translate_error(exc))
    support.notify(request, _("Changes saved."))
    return support.redirect(f"/admin/users/{user_id}")


@router.post("/users/{user_id}/link", response_class=HTMLResponse)
def welcome_link(request: Request, user_id: int, csrf: Annotated[str, Form()] = "") -> Response:
    """A new one-time sign-in link for someone, shown once to the admin to send them."""
    account = _admin_post(request, csrf)
    sessions = support.sessions_of(request)
    target = accounts.find_account(sessions, user_id)
    if target is None:
        raise HTTPException(404)
    if target.is_blocked:
        return _user_page(
            request,
            account,
            user_id,
            status_code=400,
            problem=_("Unblock {name} before sending them a sign-in link.", name=target.name),
        )
    if target.is_admin and target.id != account.id:
        # A link signs in as that person: another admin's account is theirs to open.
        raise HTTPException(403, "Only admins can open this page.")
    logger.info("Admin #%d made a sign-in link for user #%d", account.id, user_id)
    link = accounts.create_welcome_link(
        sessions, target, support.settings_of(request).dashboard_url
    )
    return _user_page(request, account, user_id, welcome_link=link)


@router.get("/users/{user_id}/report.{kind}")
async def user_download(request: Request, user_id: int, kind: str) -> Response:
    account = await run_in_threadpool(_admin_or_page, request)
    if isinstance(account, Response):
        return account
    settings = support.settings_of(request)

    def read() -> UserReport:
        try:
            return user_report(
                support.sessions_of(request),
                user_id,
                now=utcnow(),
                rules=settings.insight_rules(),
            )
        except UserNotFoundError:
            raise HTTPException(404) from None

    return await _export(
        request,
        kind,
        _USER_WRITERS,
        read,
        products=lambda report: report.products,
        name=lambda report: f"{_slug(report.person.name)}-{file_stamp(report.generated_at)}",
    )


@router.get("/subscriptions/report.{kind}")
async def subscriptions_download(request: Request, kind: str) -> Response:
    account = await run_in_threadpool(_admin_or_page, request)
    if isinstance(account, Response):
        return account
    settings = support.settings_of(request)
    return await _export(
        request,
        kind,
        _SUBSCRIPTIONS_WRITERS,
        lambda: subscriptions_report(
            support.sessions_of(request), now=utcnow(), rules=settings.insight_rules()
        ),
        products=lambda report: (line.product for line in report.lines),
        name=lambda report: f"subscriptions-{file_stamp(report.generated_at)}",
    )


# Writes a report as a file, with the products' photos by product id.
type _Writer[R] = Callable[[R, Mapping[int, bytes]], bytes]


async def _export[R](
    request: Request,
    kind: str,
    writers: Mapping[str, _Writer[R]],
    read: Callable[[], R],
    *,
    products: Callable[[R], Iterable[ProductLine]],
    name: Callable[[R], str],
) -> Response:
    """A report as a `kind` file (pdf or xlsx). Only a few at once (`exports`): each holds a
    whole report in memory. Reading and writing it run in the threadpool."""
    writer = writers.get(kind)
    if writer is None:
        raise HTTPException(404)
    async with request.app.state.exports:
        report = await run_in_threadpool(read)
        photos = await request.app.state.fetch_photos(photo_sources(products(report)))
        content = await run_in_threadpool(writer, report, photos)
    return _download(content, kind, f"{name(report)}.{kind}")


_USER_WRITERS: dict[str, _Writer[UserReport]] = {
    "pdf": pdf.user_pdf,
    "xlsx": excel.user_workbook,
}
_SUBSCRIPTIONS_WRITERS: dict[str, _Writer[SubscriptionsReport]] = {
    "pdf": pdf.subscriptions_pdf,
    "xlsx": excel.subscriptions_workbook,
}
_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _download(content: bytes, kind: str, filename: str) -> Response:
    return Response(
        content,
        media_type=_MEDIA_TYPES[kind],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"; '
            f"filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


def _slug(name: str) -> str:
    """A file name from a person's name: "Ana López" -> "ana-lopez"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:60] or "user"


def _main_admin_rule(request: Request) -> dict[str, Any]:
    settings = support.settings_of(request)
    return {"admin_email": settings.admin_email, "owner_chat": settings.telegram_chat_id}


@router.post("/users/{user_id}/role")
def set_role(
    request: Request,
    user_id: int,
    admin: Annotated[bool, Form()] = False,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = _admin_post(request, csrf)
    rule = _main_admin_rule(request)
    if not accounts.is_main_admin(account, **rule):
        raise HTTPException(403, "Only the main admin can change roles.")
    try:
        user = accounts.set_admin(
            support.sessions_of(request), account, user_id, admin=admin, **rule
        )
    except (UserNotFoundError, accounts.RoleError) as exc:
        return _problem(request, exc)
    if admin:
        support.notify(request, _("{name} is now an admin.", name=user.name))
    else:
        support.notify(request, _("{name} is now a regular user.", name=user.name))
    return support.redirect("/admin/users")


async def _tell(request: Request, user: accounts.Account, text: str, done: str) -> None:
    """Tells the person in Telegram, like the bot's /approve and /reject do; `done` is the
    admin's notice, with a warning added when Telegram did not take the message."""
    if user.chat_id is None:
        support.notify(request, done)
        return
    try:
        with i18n.use_language(support.settings_of(request).bot_language):
            translated = i18n.gettext(text)
        await request.app.state.send_telegram(user.chat_id, translated)
    except Exception:  # Telegram down or the bot blocked: the decision itself is saved
        logger.warning("Could not tell user #%s in Telegram", user.id, exc_info=True)
        support.notify(
            request, done, warning=_("Telegram did not take the message, so tell them yourself.")
        )
    else:
        support.notify(request, done)


@router.post("/users/{user_id}/approve")
async def approve_user(
    request: Request, user_id: int, csrf: Annotated[str, Form()] = ""
) -> Response:
    await run_in_threadpool(_admin_post, request, csrf)
    try:
        user = await run_in_threadpool(accounts.approve, support.sessions_of(request), user_id)
    except UserNotFoundError as exc:
        return _problem(request, exc)
    done = _("{name} can now use Price Monitor.", name=user.name)
    await _tell(request, user, accounts.APPROVED_MESSAGE, done)
    return support.redirect("/admin/users")


@router.post("/users/{user_id}/reject")
async def reject_user(
    request: Request, user_id: int, csrf: Annotated[str, Form()] = ""
) -> Response:
    await run_in_threadpool(_admin_post, request, csrf)
    try:
        user = await run_in_threadpool(accounts.reject, support.sessions_of(request), user_id)
    except UserNotFoundError as exc:
        return _problem(request, exc)
    await _tell(
        request, user, accounts.REJECTED_MESSAGE, _("{name} was turned down.", name=user.name)
    )
    return support.redirect("/admin/users")


@router.post("/users/{user_id}/block")
def block_user(
    request: Request,
    user_id: int,
    blocked: Annotated[bool, Form()] = False,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    _admin_post(request, csrf)
    try:
        user = accounts.set_blocked(support.sessions_of(request), user_id, blocked=blocked)
    except (UserNotFoundError, accounts.RoleError) as exc:
        return _problem(request, exc)
    if blocked:
        support.notify(request, _("{name} was blocked.", name=user.name))
    else:
        support.notify(request, _("{name} was unblocked.", name=user.name))
    return support.redirect("/admin/users")


def _problem(request: Request, exc: Exception) -> Response:
    problem = translate_error(exc)
    support.notify(request, problem, warning=problem)
    return support.redirect("/admin/users")


# Products


@router.get("/products", response_class=HTMLResponse)
def products_page(request: Request) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    with support.sessions_of(request)() as session:
        followers = dict(
            session.execute(
                select(Subscription.product_id, func.count()).group_by(Subscription.product_id)
            ).all()
        )
        total = _total(session, Product)
        products = session.scalars(select(Product).order_by(Product.id.desc()).limit(_MAX_ROWS))
        rows = [
            {
                "id": product.id,
                "name": product.name,
                "url": product.url,
                "host": views.host(product.url),
                "followers": followers.get(product.id, 0),
                "browser": product.needs_browser,
                "failures": product.consecutive_failures,
                "checked": _when(product.last_checked_at),
                "error": product.last_error,
            }
            for product in products
        ]
    return _page(request, account, "products", products=rows, total=total)


# Subscriptions


@router.get("/subscriptions", response_class=HTMLResponse)
def subscriptions_page(request: Request) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    with support.sessions_of(request)() as session:
        total = _total(session, Subscription)
        subscriptions = session.scalars(
            select(Subscription)
            .options(selectinload(Subscription.user), selectinload(Subscription.product))
            .order_by(Subscription.id.desc())
            .limit(_MAX_ROWS)
        )
        rows = [
            {
                "id": s.id,
                "user": s.user.name,
                "product_id": s.product_id,
                "product": s.product.name,
                "target": _money(s.target_price_cents),
                "active": s.is_active,
                "notified": s.target_notified,
                "created": _when(s.created_at),
            }
            for s in subscriptions
        ]
    return _page(request, account, "subscriptions", subscriptions=rows, total=total)


# Alerts


@router.get("/alerts", response_class=HTMLResponse)
def alerts_page(request: Request) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    with support.sessions_of(request)() as session:
        total = _total(session, Alert)
        alerts = session.scalars(
            select(Alert)
            .options(selectinload(Alert.user), selectinload(Alert.product))
            .order_by(Alert.id.desc())
            .limit(_MAX_ROWS)
        )
        rows = [
            {
                "id": alert.id,
                "user": alert.user.name,
                "product": alert.product.name,
                "reasons": ", ".join(
                    _(views.REASON_LABELS.get(reason, reason))
                    for reason in alert.reasons.split(",")
                    if reason
                ),
                "price": _money(alert.price_cents),
                "created": _when(alert.created_at),
                "state": "delivered"
                if alert.delivered_at
                else "gave up"
                if alert.gave_up_at
                else "pending",
            }
            for alert in alerts
        ]
    return _page(request, account, "alerts", alerts=rows, total=total)


# Invites


@router.get("/invites", response_class=HTMLResponse)
def invites_page(request: Request) -> Response:
    account = _admin_or_page(request)
    if isinstance(account, Response):
        return account
    return _invites(request, account)


def _invites(
    request: Request, account: accounts.Account, *, new_invite: str | None = None
) -> Response:
    now = utcnow()
    with support.sessions_of(request)() as session:
        names = dict(session.execute(select(User.id, User.name)).all())
        invites = session.scalars(select(Invite).order_by(Invite.id.desc()).limit(_MAX_ROWS))
        rows = [
            {
                "id": invite.id,
                "by": names.get(invite.created_by_id) if invite.created_by_id else None,
                "created": _when(invite.created_at),
                "expires": _when(invite.expires_at),
                "used_by": names.get(invite.used_by_id) if invite.used_by_id else None,
                "used": _when(invite.used_at),
                "state": "used"
                if invite.used_at
                else "expired"
                if invite.expires_at <= now
                else "open",
            }
            for invite in invites
        ]
    page = _page(
        request,
        account,
        "invites",
        invites=rows,
        new_invite=new_invite,
        days=accounts.INVITE_LIFETIME.days,
    )
    return page


@router.post("/invites", response_class=HTMLResponse)
async def create_invite(request: Request, csrf: Annotated[str, Form()] = "") -> Response:
    account = await run_in_threadpool(_admin_post, request, csrf)
    code = await run_in_threadpool(accounts.create_invite, support.sessions_of(request), account)
    # The code is never stored, so this response is the one time it is shown. It is answered
    # here, not after a redirect, so the link never sits in a cookie (signed, not encrypted).
    link = accounts.invite_link(await support.bot_username(request), code)
    return await run_in_threadpool(_invites, request, account, new_invite=link)


@router.post("/invites/{invite_id}/revoke")
def revoke_invite(request: Request, invite_id: int, csrf: Annotated[str, Form()] = "") -> Response:
    _admin_post(request, csrf)
    if accounts.revoke_invite(support.sessions_of(request), invite_id):
        support.notify(request, _("Invite revoked."))
    else:
        problem = _("That invite was already used or no longer exists.")
        support.notify(request, problem, warning=problem)
    return support.redirect("/admin/invites")
