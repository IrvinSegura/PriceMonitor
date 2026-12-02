"""The admin panel at /admin (SQLAdmin): users, products, subscriptions, alerts and invites,
for admins only. It uses the dashboard's own sign-in: anyone else is sent back to "/".

What changes data through the app's rules stays out of it: products are added through the
dashboard or the bot (the page is read first), sign-in tokens are never shown, and accounts
are blocked rather than deleted. Its forms post with the same SameSite=Lax session cookie,
and every post must also come from this site (its Origin header), since they carry no CSRF
token.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar
from urllib.parse import urlsplit

from fastapi import FastAPI
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from price_monitor.core.money import format_money, from_cents
from price_monitor.services.accounts import Account
from price_monitor.storage.models import Alert, Invite, Product, Subscription, User


class _AdminsOnly(AuthenticationBackend):
    def __init__(self, secret: str, current_account: Callable[[Request], Account | None]) -> None:
        super().__init__(secret_key=secret, session_cookie="pm_admin", same_site="lax")
        self._current_account = current_account

    async def login(self, request: Request) -> bool:
        return False  # people sign in on the dashboard, never with SQLAdmin's own form

    async def logout(self, request: Request) -> bool:
        return True

    async def authenticate(self, request: Request) -> Response | bool:
        account = await run_in_threadpool(self._current_account, request)  # reads the database
        if account is None or not account.is_admin or account.is_blocked:
            return RedirectResponse("/", status_code=303)
        if request.method not in _SAFE_METHODS and not _same_origin(request):
            # SQLAdmin's forms carry no CSRF token, and SameSite=Lax still lets a sibling
            # subdomain post; browsers always send Origin on posts, so it must be this site.
            return Response("Cross-site request refused", status_code=403)
        return True


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _same_origin(request: Request) -> bool:
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source:
        return False
    return urlsplit(source).netloc == request.url.netloc


def _cents(column: str) -> Callable[[Any, Any], str]:
    def show(model: Any, _attribute: Any) -> str:
        cents = getattr(model, column)
        return "-" if cents is None else format_money(from_cents(cents), None)

    return show


class UserAdmin(ModelView, model=User):
    can_export = False  # names people chose could run as formulas in a spreadsheet
    name_plural = "Users"
    icon = "fa-solid fa-user"
    column_list: ClassVar = [
        User.id,
        User.name,
        User.email,
        User.oidc_provider,
        User.telegram_chat_id,
        User.is_admin,
        User.is_pending,
        User.is_blocked,
        User.created_at,
    ]
    column_searchable_list: ClassVar = [User.name, User.email]
    column_sortable_list: ClassVar = [User.id, User.name, User.created_at]
    # Every change goes through Admin > Users, which keeps their rules: only the main admin
    # changes roles or edits other admins, and admins cannot be blocked.
    can_edit = False
    can_create = False
    can_delete = False  # block instead: deleting would take their products and alerts along


class ProductAdmin(ModelView, model=Product):
    can_export = False
    name_plural = "Products"
    icon = "fa-solid fa-tag"
    column_list: ClassVar = [
        Product.id,
        Product.name,
        Product.url,
        Product.needs_browser,
        Product.consecutive_failures,
        Product.last_checked_at,
        Product.last_error,
    ]
    column_searchable_list: ClassVar = [Product.name, Product.url]
    column_sortable_list: ClassVar = [Product.id, Product.name, Product.last_checked_at]
    form_columns: ClassVar = [Product.name, Product.css_selector, Product.needs_browser]
    can_create = False


class SubscriptionAdmin(ModelView, model=Subscription):
    can_export = False
    name_plural = "Subscriptions"
    icon = "fa-solid fa-bell"
    column_list: ClassVar = [
        Subscription.id,
        Subscription.user_id,
        Subscription.product_id,
        Subscription.target_price_cents,
        Subscription.is_active,
        Subscription.target_notified,
        Subscription.created_at,
    ]
    column_labels: ClassVar = {Subscription.target_price_cents: "Target"}
    column_formatters: ClassVar = {Subscription.target_price_cents: _cents("target_price_cents")}
    form_columns: ClassVar = [Subscription.is_active]
    can_create = False


class AlertAdmin(ModelView, model=Alert):
    can_export = False
    name_plural = "Alerts"
    icon = "fa-solid fa-envelope"
    column_list: ClassVar = [
        Alert.id,
        Alert.user_id,
        Alert.product_id,
        Alert.reasons,
        Alert.price_cents,
        Alert.created_at,
        Alert.delivered_at,
        Alert.gave_up_at,
    ]
    column_labels: ClassVar = {Alert.price_cents: "Price"}
    column_formatters: ClassVar = {Alert.price_cents: _cents("price_cents")}
    column_default_sort: ClassVar = [(Alert.id, True)]
    can_create = False
    can_edit = False
    can_delete = False


class InviteAdmin(ModelView, model=Invite):
    can_export = False
    name_plural = "Invites"
    icon = "fa-solid fa-ticket"
    # The code itself is never stored; deleting an unused invite revokes it.
    column_list: ClassVar = [
        Invite.id,
        Invite.created_by_id,
        Invite.created_at,
        Invite.expires_at,
        Invite.used_by_id,
        Invite.used_at,
    ]
    can_create = False
    can_edit = False


def mount_admin(
    app: FastAPI,
    sessions: sessionmaker[Session],
    *,
    secret: str,
    current_account: Callable[[Request], Account | None],
) -> Admin:
    admin = Admin(
        app,
        session_maker=sessions,
        title="Price Monitor admin",
        authentication_backend=_AdminsOnly(secret, current_account),
    )
    for view in (UserAdmin, ProductAdmin, SubscriptionAdmin, AlertAdmin, InviteAdmin):
        admin.add_view(view)
    return admin
