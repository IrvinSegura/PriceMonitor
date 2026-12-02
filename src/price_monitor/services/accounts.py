"""Accounts: who is using the bot or the dashboard, registration, invites and sign-in.

An account has a Telegram chat, a Google or Facebook identity, or both. People get one by
starting the bot or by signing in to the dashboard, and PM_REGISTRATION decides who may:

- open (default): everyone gets an account at once.
- approval: anyone can ask; the account waits until an admin sends /approve.
- invite: the bot needs a one-time link from an admin's /invite; Google sign-ups wait for
  approval as above.

The dashboard signs people in with Google, Facebook or a one-time link the bot sends on
/login; each sign-in opens a session kept in a cookie. Someone signed in with a provider
connects their Telegram chat by sending the bot a one-time link code; if that chat already has
an account, the identity moves to it, so existing bot users (the owner included) can sign in
with Google or Facebook too. Someone already signed in can also add a provider directly.
Accounts are never matched by email or name: only by something the person proved they control
on both sides. The one exception is the main admin's email (PM_ADMIN_EMAIL), set by whoever
runs the server and only trusted from Google, which hands over verified emails alone.

Every new account is a regular user. Only the main admin gives or takes the admin role.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from urllib.parse import quote

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from price_monitor.errors import UserFacingError
from price_monitor.services.products import InvalidInputError
from price_monitor.storage.models import Alert, AuthToken, Invite, Subscription, User, utcnow
from price_monitor.storage.users import (
    LINK,
    SESSION,
    SIGN_IN_LINK,
    UserNotFoundError,
    UserRepository,
)

Registration = Literal["approval", "invite", "open"]

INVITE_LIFETIME = timedelta(days=7)
SIGN_IN_LINK_LIFETIME = timedelta(minutes=10)
# The sign-in link an admin sends to someone they made an account for.
WELCOME_LINK_LIFETIME = timedelta(days=7)
# Long enough to install Telegram on a phone first; the dashboard makes a new one when needed.
LINK_CODE_LIFETIME = timedelta(minutes=30)
# Telegram passes /start parameters of up to 64 letters, digits, "_" and "-". Invite codes
# never start with this, so the bot tells the two apart without looking anything up.
LINK_CODE_PREFIX = "link-"

# What the bot tells someone once an admin decides on their sign-up, from the bot or the
# dashboard.
APPROVED_MESSAGE = (
    "✅ Your account was approved! Send /help to see what I can do, or go back to the dashboard."
)
REJECTED_MESSAGE = "Sorry, your request for an account was turned down."


class RegistrationError(UserFacingError):
    pass


class RoleError(UserFacingError):
    pass


# Sign-in providers whose emails are verified: Facebook may hand over one it never checked.
_VERIFIED_EMAIL_PROVIDERS = frozenset({"google"})


def is_main_admin(account: Account, *, admin_email: str, owner_chat: str | None) -> bool:
    """Whether this account is the main admin: the one signing in with Google as
    PM_ADMIN_EMAIL or, without that setting, the owner's chat (PM_TELEGRAM_CHAT_ID)."""
    if admin_email:
        return _is_admin_email(account.provider, account.email, admin_email)
    return bool(owner_chat) and account.chat_id == owner_chat


def _is_admin_email(provider: str | None, email: str | None, admin_email: str) -> bool:
    return (
        bool(admin_email)
        and provider in _VERIFIED_EMAIL_PROVIDERS
        and email is not None
        and email.strip().casefold() == admin_email.strip().casefold()
    )


def set_admin(
    sessions: sessionmaker[Session],
    actor: Account,
    user_id: int,
    *,
    admin: bool,
    admin_email: str,
    owner_chat: str | None,
) -> Account:
    """Gives or takes the admin role; only the main admin may. Raises RoleError or
    UserNotFoundError."""
    if not is_main_admin(actor, admin_email=admin_email, owner_chat=owner_chat):
        raise RoleError("Only the main admin can change roles")
    with sessions.begin() as session:
        users = UserRepository(session)
        user = users.get(user_id)
        if user.id == actor.id:
            raise RoleError("You can't change your own role")
        if admin and (user.is_blocked or user.is_pending):
            raise RoleError("Approve or unblock {name} before making them an admin", name=user.name)
        if not admin and owner_chat and user.telegram_chat_id == owner_chat:
            # ensure_owner makes that chat an admin again on every start.
            raise RoleError(
                "{name} is the owner set in PM_TELEGRAM_CHAT_ID and stays an admin",
                name=user.name,
            )
        if admin and not user.is_admin:
            # A link made for a regular user must not open an admin session.
            users.revoke_links(user.id, now=utcnow())
        user.is_admin = admin
        return Account.from_user(user)


def rename(sessions: sessionmaker[Session], account: Account, name: str) -> Account:
    """Changes the name shown in the dashboard and to the admins. Raises InvalidInputError."""
    name = _clean_name(name)
    with sessions.begin() as session:
        user = UserRepository(session).get(account.id)
        user.name = name
        return Account.from_user(user)


def create_user(sessions: sessionmaker[Session], *, name: str, email: str) -> Account:
    """An account an admin makes for someone: a regular user, approved, who signs in with the
    link from `create_welcome_link`. The email is only for reference: it never signs anyone in
    or makes them an admin. Raises InvalidInputError."""
    name = _clean_name(name)
    address = _clean_email(email)
    with sessions.begin() as session:
        return Account.from_user(
            UserRepository(session).add(name=name, chat_id=None, email=address)
        )


def edit_user(
    sessions: sessionmaker[Session],
    actor: Account,
    user_id: int,
    *,
    name: str,
    email: str,
    admin_email: str,
    owner_chat: str | None,
) -> Account:
    """Changes someone's name, and their email when they don't sign in with Google or
    Facebook (those keep the provider's own). Other admins' accounts are the main admin's to
    edit. Raises InvalidInputError, RoleError or UserNotFoundError."""
    name = _clean_name(name)
    with sessions.begin() as session:
        user = UserRepository(session).get(user_id)
        if (
            user.is_admin
            and user.id != actor.id
            and not is_main_admin(actor, admin_email=admin_email, owner_chat=owner_chat)
        ):
            raise RoleError("Only the main admin can edit other admins")
        user.name = name
        if user.oidc_provider is None:
            user.email = _clean_email(email)
        return Account.from_user(user)


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise InvalidInputError("Write a name")
    if len(name) > _MAX_NAME_LENGTH:
        raise InvalidInputError("Use at most {count} characters", count=_MAX_NAME_LENGTH)
    return name


def _clean_email(email: str) -> str | None:
    email = email.strip()
    if not email:
        return None
    if len(email) > _MAX_EMAIL_LENGTH or not _EMAIL.fullmatch(email):
        raise InvalidInputError("{email} is not a valid email address", email=email[:80])
    return email


_MAX_NAME_LENGTH = 100
_MAX_EMAIL_LENGTH = 320
# Something@something.something, no spaces: enough to catch typos; nothing is sent to it.
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class LinkError(UserFacingError):
    """A link code that cannot connect this chat; the message says why."""


@dataclass(frozen=True)
class Account:
    id: int
    name: str
    chat_id: str | None
    is_admin: bool
    is_blocked: bool = False
    is_pending: bool = False
    email: str | None = None
    # The OpenID Connect provider it signs in with ("google"), if any.
    provider: str | None = None

    @classmethod
    def from_user(cls, user: User) -> Account:
        return cls(
            user.id,
            user.name,
            user.telegram_chat_id,
            user.is_admin,
            user.is_blocked,
            user.is_pending,
            user.email,
            user.oidc_provider,
        )


@dataclass(frozen=True)
class ConnectedChat:
    account: Account
    # The chat already had an account, which the Google identity was moved to.
    merged: bool
    # The chat has an account and nothing was joined yet: who would sign in to it, for the
    # chat to confirm.
    to_confirm: str | None = None
    # The sign-in provider of `to_confirm`, and whether it vouched for its email; if not,
    # `to_confirm` is the name, which anyone can choose.
    provider: str | None = None
    verified: bool = False
    # `to_confirm` is for a chat with no account yet: it would become that account's chat.
    new_chat: bool = False


def ensure_owner(sessions: sessionmaker[Session], chat_id: str | None) -> Account:
    with sessions.begin() as session:
        return Account.from_user(UserRepository(session).ensure_owner(chat_id or None))


def account_for_chat(sessions: sessionmaker[Session], chat_id: str) -> Account | None:
    with sessions() as session:
        user = UserRepository(session).find_by_chat(chat_id)
        return None if user is None else Account.from_user(user)


def find_account(sessions: sessionmaker[Session], user_id: int) -> Account | None:
    with sessions() as session:
        user = UserRepository(session).find(user_id)
        return None if user is None else Account.from_user(user)


def register(
    sessions: sessionmaker[Session],
    *,
    chat_id: str,
    name: str,
    invite_code: str | None,
    registration: Registration,
) -> Account:
    """Creates the account of a new chat, using up its invite when one is needed. Without an
    invite, it is pending under "approval" and refused under "invite"."""
    now = utcnow()
    with sessions.begin() as session:
        users = UserRepository(session)
        existing = users.find_by_chat(chat_id)
        if existing is not None:
            return Account.from_user(existing)
        invite = users.find_open_invite(invite_code, now=now) if invite_code else None
        if invite_code and invite is None:
            raise RegistrationError(
                "That invite link is not valid: it was already used or it expired. "
                "Ask for a new one."
            )
        if invite is None and registration == "invite":
            raise RegistrationError("This bot is private. Ask its owner for an invite link.")
        user = users.add(
            name=name, chat_id=chat_id, is_pending=invite is None and registration == "approval"
        )
        if invite is not None and not users.use_up_invite(invite, user, now=now):
            # Another sign-up used it at the same moment; the transaction rolls back.
            raise RegistrationError(
                "That invite link is not valid: it was already used or it expired. "
                "Ask for a new one."
            )
        return Account.from_user(user)


def sign_in_with_identity(
    sessions: sessionmaker[Session],
    *,
    provider: str,
    subject: str,
    email: str | None,
    name: str | None,
    registration: Registration,
    admin_email: str = "",
) -> Account:
    """The account of someone the sign-in provider vouched for, created on their first
    sign-in as a regular user: ready under "open", waiting for an admin's approval
    otherwise. The main admin (PM_ADMIN_EMAIL) is made an admin, ready, on every sign-in,
    so no one can lock them out."""
    with sessions.begin() as session:
        users = UserRepository(session)
        user = users.find_by_identity(provider, subject)
        if user is None:
            user = users.add(
                name=(name or (email or "").split("@")[0] or "User").strip(),
                chat_id=None,
                is_pending=registration != "open",
                identity=(provider, subject),
                email=email,
            )
        elif email and user.email != email:
            user.email = email[:320]  # changed at the provider
        if _is_admin_email(provider, email, admin_email):
            user.is_admin = True
            user.is_pending = False
            user.is_blocked = False
        return Account.from_user(user)


def open_session(sessions: sessionmaker[Session], account: Account, *, lifetime: timedelta) -> str:
    """A new dashboard session for someone who just signed in with a provider."""
    with sessions.begin() as session:
        users = UserRepository(session)
        return users.create_token(
            users.get(account.id), kind=SESSION, lifetime=lifetime, now=utcnow()
        )


def add_identity(
    sessions: sessionmaker[Session],
    account: Account,
    *,
    provider: str,
    subject: str,
    email: str | None,
) -> Account:
    """Lets a signed-in account sign in with a provider from now on. The person proved both
    sides: their dashboard session and the provider's sign-in."""
    with sessions.begin() as session:
        users = UserRepository(session)
        user = users.get(account.id)
        owner = users.find_by_identity(provider, subject)
        if owner is not None and owner.id != user.id:
            raise LinkError("That account already signs in to another Price Monitor account.")
        if owner is None:
            if user.oidc_subject is not None:
                raise LinkError(
                    "You already sign in with {who}; an account can have one sign-in.",
                    who=user.email or user.oidc_provider,
                )
            user.oidc_provider, user.oidc_subject = provider, subject
            user.email = email[:320] if email else None
        return Account.from_user(user)


def account_for_identity(
    sessions: sessionmaker[Session], provider: str, subject: str
) -> Account | None:
    with sessions() as session:
        user = UserRepository(session).find_by_identity(provider, subject)
        return None if user is None else Account.from_user(user)


def admin_chats(sessions: sessionmaker[Session]) -> list[str]:
    with sessions() as session:
        return UserRepository(session).admin_chats()


def approve(sessions: sessionmaker[Session], user_id: int) -> Account:
    with sessions.begin() as session:
        user = _pending_user(UserRepository(session), user_id)
        user.is_pending = False
        return Account.from_user(user)


def reject(sessions: sessionmaker[Session], user_id: int) -> Account:
    """Declines a sign-up request. The account stays, blocked, so the same person cannot ask
    again and again; /unblock lets them in after all."""
    with sessions.begin() as session:
        users = UserRepository(session)
        user = _pending_user(users, user_id)
        user.is_pending = False
        user.is_blocked = True
        users.revoke_sessions(user.id, now=utcnow())
        return Account.from_user(user)


def _pending_user(users: UserRepository, user_id: int) -> User:
    user = users.get(user_id)
    # A blocked request was settled already (rejected, or blocked from the bot).
    if not user.is_pending or user.is_blocked:
        raise UserNotFoundError("User #{id} is not waiting for approval", id=user_id)
    return user


# Connecting Telegram to an account made with Google


def create_link_code(
    sessions: sessionmaker[Session], account: Account, *, secret: str | None = None
) -> str:
    """A new code that connects a Telegram chat to `account`. `secret` is its random part
    when the caller derives it (see `derive_link_secret`); by default a new random one."""
    with sessions.begin() as session:
        users = UserRepository(session)
        return users.create_token(
            users.get(account.id),
            kind=LINK,
            lifetime=LINK_CODE_LIFETIME,
            now=utcnow(),
            prefix=LINK_CODE_PREFIX,
            secret=secret,
        )


def derive_link_secret(key: bytes, account_id: int, nonce: str) -> str:
    """The random part of a link code, made from a server-side key and a nonce. The dashboard
    keeps only the nonce in its cookie (signed, not encrypted) and makes the same code again
    on each reload, so the cookie alone never connects anyone's chat."""
    digest = hmac.new(key, f"link-code:{account_id}:{nonce}".encode(), hashlib.sha256).digest()
    # URL-safe and short enough for Telegram's /start parameter (64 characters at most).
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def is_link_code(code: str) -> bool:
    return code.startswith(LINK_CODE_PREFIX)


def connect_chat(
    sessions: sessionmaker[Session], code: str, *, chat_id: str, confirmed: bool = False
) -> ConnectedChat:
    """Connects the Telegram chat that sent a link code to the account that showed it.

    A chat without an account becomes that account's chat, and a chat with one keeps it while
    the Google identity moves there; either only once the chat confirms it (`confirmed`). A
    link code can be sent to someone else: joining would let its owner sign in as them, and a
    new chat would get the owner's alerts and act as their account.
    Telegram can be connected long after signing up, so the products tracked meanwhile move
    there too (one the chat's account already tracks keeps that account's settings), and the
    account the code came from is then deleted."""
    now = utcnow()
    with sessions.begin() as session:
        users = UserRepository(session)
        token = users.find_token(code, kind=LINK, now=now)
        used_up = LinkError(
            "That link has expired or was already used. Open the dashboard again for a new one."
        )
        if token is None:
            raise used_up
        web_user = users.get(token.user_id)
        if web_user.telegram_chat_id is not None:
            if web_user.telegram_chat_id == chat_id:
                users.use_up(token, now=now)
                return ConnectedChat(Account.from_user(web_user), merged=False)
            raise LinkError("That account is already connected to another Telegram chat.")
        verified = web_user.oidc_provider in _VERIFIED_EMAIL_PROVIDERS and bool(web_user.email)
        chat_user = users.find_by_chat(chat_id)
        if chat_user is None:
            if not confirmed:
                return ConnectedChat(
                    Account.from_user(web_user),
                    merged=False,
                    to_confirm=web_user.email if verified else web_user.name,
                    provider=web_user.oidc_provider,
                    verified=verified,
                    new_chat=True,
                )
            if not users.use_up(token, now=now):
                raise used_up
            web_user.telegram_chat_id = chat_id
            return ConnectedChat(Account.from_user(web_user), merged=False)

        if chat_user.is_blocked:
            raise LinkError("This account is blocked.")
        if chat_user.oidc_subject is not None:
            where = chat_user.email or "another account"
            raise LinkError(
                "Your account already signs in with {where}. Sign out of the dashboard and "
                "sign in with that one.",
                where=where,
            )
        if web_user.is_admin:
            raise LinkError(
                "That dashboard account is an admin, so it cannot be joined to this one. Ask "
                "an admin for help."
            )
        if chat_user.is_admin and not verified:
            # Anyone can put an admin's email on a Facebook account and send them the link.
            raise LinkError("An admin account can only be joined to a Google sign-in.")
        if not confirmed:
            # An unverified email could be the chat's own, set by whoever sent the link.
            joining = web_user.email if verified else web_user.name
            return ConnectedChat(
                Account.from_user(chat_user),
                merged=False,
                to_confirm=joining,
                provider=web_user.oidc_provider,
                verified=verified,
            )
        if not users.use_up(token, now=now):
            raise used_up
        _move_products(session, from_id=web_user.id, to_id=chat_user.id)
        provider, subject, email = web_user.oidc_provider, web_user.oidc_subject, web_user.email
        # An admin's approval of either account lets the joined one in.
        approved = not web_user.is_pending
        # The browser that showed the code stays signed in, now to the account it joined.
        session.execute(
            update(AuthToken)
            .where(AuthToken.user_id == web_user.id, AuthToken.kind == SESSION)
            .values(user_id=chat_user.id)
        )
        # Deleted first, or the identity would be in two accounts at once (it is unique).
        session.expire(web_user)  # its subscriptions moved: none is deleted along with it
        session.delete(web_user)
        session.flush()
        if provider is not None:
            chat_user.oidc_provider, chat_user.oidc_subject = provider, subject
            chat_user.email = email
        else:
            # A welcome-link account has no sign-in of its own: its email is only a note.
            chat_user.email = chat_user.email or email
        if approved:
            chat_user.is_pending = False
        return ConnectedChat(Account.from_user(chat_user), merged=True)


def _move_products(session: Session, *, from_id: int, to_id: int) -> None:
    """Gives one account's products and alerts to another, skipping products it has."""
    tracked = select(Subscription.product_id).where(Subscription.user_id == to_id)
    session.execute(
        delete(Subscription).where(
            Subscription.user_id == from_id, Subscription.product_id.in_(tracked)
        )
    )
    session.execute(
        update(Subscription).where(Subscription.user_id == from_id).values(user_id=to_id)
    )
    session.execute(update(Alert).where(Alert.user_id == from_id).values(user_id=to_id))


def create_invite(sessions: sessionmaker[Session], admin: Account) -> str:
    with sessions.begin() as session:
        users = UserRepository(session)
        return users.create_invite(users.get(admin.id), lifetime=INVITE_LIFETIME, now=utcnow())


def invite_link(bot_username: str | None, code: str) -> str:
    if bot_username:
        return f"https://t.me/{bot_username}?start={code}"
    return f"/start {code}"


def revoke_invite(sessions: sessionmaker[Session], invite_id: int) -> bool:
    """Deletes an invite nobody has used; False when it was used (or gone) by now."""
    with sessions.begin() as session:
        # One conditional statement, so an invite used meanwhile is never deleted.
        result = session.execute(
            delete(Invite).where(Invite.id == invite_id, Invite.used_at.is_(None))
        )
        return bool(getattr(result, "rowcount", 0))


def set_blocked(sessions: sessionmaker[Session], user_id: int, *, blocked: bool) -> Account:
    with sessions.begin() as session:
        users = UserRepository(session)
        user = users.get(user_id)
        if blocked and user.is_admin:
            raise RoleError("Admins cannot be blocked")
        user.is_blocked = blocked
        if not blocked:
            user.is_pending = False  # unblocking someone lets them in
        if blocked:
            users.revoke_sessions(user.id, now=utcnow())
        return Account.from_user(user)


# Dashboard sign-in


def create_sign_in_link(
    sessions: sessionmaker[Session],
    account: Account,
    dashboard_url: str,
    *,
    lifetime: timedelta = SIGN_IN_LINK_LIFETIME,
) -> str:
    with sessions.begin() as session:
        users = UserRepository(session)
        token = users.create_token(
            users.get(account.id), kind=SIGN_IN_LINK, lifetime=lifetime, now=utcnow()
        )
    return f"{dashboard_url.rstrip('/')}/?login={quote(token)}"


def create_welcome_link(
    sessions: sessionmaker[Session], account: Account, dashboard_url: str
) -> str:
    """A one-time sign-in link an admin sends to someone, valid for a week: for an account
    the admin made, or for anyone who can't sign in otherwise."""
    return create_sign_in_link(sessions, account, dashboard_url, lifetime=WELCOME_LINK_LIFETIME)


def start_session(
    sessions: sessionmaker[Session], sign_in_token: str, *, lifetime: timedelta
) -> tuple[str, Account] | None:
    """Trades a one-time sign-in token for a session token; None if the link is no good."""
    now = utcnow()
    with sessions.begin() as session:
        users = UserRepository(session)
        link = users.find_token(sign_in_token, kind=SIGN_IN_LINK, now=now)
        if link is None or not users.use_up(link, now=now):  # one use only
            return None
        user = users.get(link.user_id)
        session_token = users.create_token(user, kind=SESSION, lifetime=lifetime, now=now)
        return session_token, Account.from_user(user)


def account_for_session(sessions: sessionmaker[Session], session_token: str) -> Account | None:
    with sessions() as session:
        users = UserRepository(session)
        token = users.find_token(session_token, kind=SESSION, now=utcnow())
        return None if token is None else Account.from_user(users.get(token.user_id))


def end_session(sessions: sessionmaker[Session], session_token: str) -> None:
    now = utcnow()
    with sessions.begin() as session:
        token = UserRepository(session).find_token(session_token, kind=SESSION, now=now)
        if token is not None:
            token.revoked_at = now


def end_all_sessions(sessions: sessionmaker[Session], account: Account) -> int:
    with sessions.begin() as session:
        return UserRepository(session).revoke_sessions(account.id, now=utcnow())
