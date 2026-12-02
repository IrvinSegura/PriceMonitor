"""Data access for users, dashboard sign-in tokens, Telegram link codes and invites."""

import hashlib
import secrets
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from price_monitor.errors import UserFacingError
from price_monitor.storage.models import AuthToken, Invite, Subscription, User

# The one-time sign-in link the bot's /login sends. Stored as "login" in auth_tokens.kind.
SIGN_IN_LINK = "login"
SESSION = "session"
# The code someone signed in with Google sends to the bot to connect their Telegram chat.
LINK = "link"


class UserNotFoundError(UserFacingError):
    pass


def hash_secret(secret: str) -> str:
    # Tokens are long and random, so a plain SHA-256 is enough; no salt or slow hash needed.
    return hashlib.sha256(secret.encode()).hexdigest()


def new_secret() -> str:
    return secrets.token_urlsafe(32)


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # Users

    def add(
        self,
        *,
        name: str,
        chat_id: str | None,
        is_admin: bool = False,
        is_pending: bool = False,
        identity: tuple[str, str] | None = None,
        email: str | None = None,
    ) -> User:
        provider, subject = identity or (None, None)
        user = User(
            name=name[:100] or "User",
            telegram_chat_id=chat_id,
            is_admin=is_admin,
            is_pending=is_pending,
            oidc_provider=provider,
            oidc_subject=subject,
            email=email[:320] if email else None,
        )
        self._session.add(user)
        self._session.flush()
        return user

    def find(self, user_id: int) -> User | None:
        return self._session.get(User, user_id)

    def get(self, user_id: int) -> User:
        user = self.find(user_id)
        if user is None:
            raise UserNotFoundError("No user with id {id}", id=user_id)
        return user

    def find_by_chat(self, chat_id: str) -> User | None:
        return self._session.scalar(select(User).where(User.telegram_chat_id == chat_id))

    def find_by_identity(self, provider: str, subject: str) -> User | None:
        return self._session.scalar(
            select(User).where(User.oidc_provider == provider, User.oidc_subject == subject)
        )

    def admin_chats(self) -> list[str]:
        """The chats of the admins who can be told about sign-up requests."""
        return [
            chat_id
            for chat_id in self._session.scalars(
                select(User.telegram_chat_id)
                .where(
                    User.is_admin.is_(True),
                    User.is_blocked.is_(False),
                    User.telegram_chat_id.is_not(None),
                )
                .order_by(User.id)
            )
            if chat_id
        ]

    def list_users(self, *, newest: int | None = None) -> Sequence[User]:
        """Everyone, oldest first; with `newest`, only that many of the newest accounts."""
        if newest is None:
            return self._session.scalars(select(User).order_by(User.id)).all()
        latest = select(User).order_by(User.id.desc()).limit(newest).subquery()
        return self._session.scalars(
            select(User).join(latest, User.id == latest.c.id).order_by(User.id)
        ).all()

    def count_users(self) -> int:
        return self._session.scalar(select(func.count()).select_from(User)) or 0

    def product_counts(self) -> dict[int, int]:
        rows = self._session.execute(
            select(Subscription.user_id, func.count()).group_by(Subscription.user_id)
        )
        return {user_id: count for user_id, count in rows}

    def ensure_owner(self, chat_id: str | None) -> User:
        """The admin the CLI acts as, linked to PM_TELEGRAM_CHAT_ID when that is set.

        With a chat ID: the user of that chat, made admin, or else the first admin without a
        chat (the owner created by the 0005 migration), or else a new admin. Without one: the
        first admin, created if there is none."""
        if chat_id:
            user = self.find_by_chat(chat_id)
            if user is not None:
                user.is_admin = True
                user.is_blocked = False
                user.is_pending = False
                return user
            unlinked = self._session.scalar(
                select(User)
                .where(User.is_admin.is_(True), User.telegram_chat_id.is_(None))
                .order_by(User.id)
            )
            if unlinked is not None:
                unlinked.telegram_chat_id = chat_id
                return unlinked
            return self.add(name="Owner", chat_id=chat_id, is_admin=True)
        owner = self._session.scalar(select(User).where(User.is_admin.is_(True)).order_by(User.id))
        return owner or self.add(name="Owner", chat_id=None, is_admin=True)

    # Dashboard sign-in

    def create_token(
        self,
        user: User,
        *,
        kind: str,
        lifetime: timedelta,
        now: datetime,
        prefix: str = "",
        secret: str | None = None,
    ) -> str:
        """A new token; only its hash is stored, so the raw value is returned once. The prefix
        tells kinds apart where they share a place, like the bot's /start. `secret` is its
        random part when the caller made it (by default, a new one)."""
        token = prefix + (secret or new_secret())
        self._session.add(
            AuthToken(
                user_id=user.id,
                kind=kind,
                token_hash=hash_secret(token),
                created_at=now,
                expires_at=now + lifetime,
            )
        )
        self._session.flush()
        return token

    def delete_expired_sign_ins(self, *, now: datetime) -> int:
        """Deletes the sign-in links, sessions and link codes that expired or were used up,
        and the invites that expired unused. Used invites stay: they say who invited whom.
        Returns how many rows went."""
        tokens = self._session.execute(
            delete(AuthToken).where(
                or_(AuthToken.expires_at <= now, AuthToken.revoked_at.is_not(None))
            )
        )
        invites = self._session.execute(
            delete(Invite).where(Invite.expires_at <= now, Invite.used_at.is_(None))
        )
        return (tokens.rowcount or 0) + (invites.rowcount or 0)  # type: ignore[attr-defined]

    def find_token(self, token: str, *, kind: str, now: datetime) -> AuthToken | None:
        """A token that is still good: right kind, not expired or revoked, user not blocked."""
        return self._session.scalar(
            select(AuthToken)
            .join(User)
            .where(
                AuthToken.token_hash == hash_secret(token),
                AuthToken.kind == kind,
                AuthToken.expires_at > now,
                AuthToken.revoked_at.is_(None),
                User.is_blocked.is_(False),
            )
        )

    def use_up(self, token: AuthToken, *, now: datetime) -> bool:
        """Marks a one-time token used. False when another request used it first: two
        requests can find it still good at once, and only one may go on."""
        result = self._session.execute(
            update(AuthToken)
            .where(AuthToken.id == token.id, AuthToken.revoked_at.is_(None))
            .values(revoked_at=now)
            .execution_options(synchronize_session=False)
        )
        used = (getattr(result, "rowcount", 0) or 0) == 1
        if used:
            token.revoked_at = now
        return used

    def revoke_sessions(self, user_id: int, *, now: datetime) -> int:
        """Revokes every token the user still holds (links included); returns how many open
        sessions that ended."""
        open_sessions = self._session.scalar(
            select(func.count())
            .select_from(AuthToken)
            .where(
                AuthToken.user_id == user_id,
                AuthToken.kind == SESSION,
                AuthToken.revoked_at.is_(None),
                AuthToken.expires_at > now,
            )
        )
        self._session.execute(
            update(AuthToken)
            .where(AuthToken.user_id == user_id, AuthToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        return open_sessions or 0

    def revoke_links(self, user_id: int, *, now: datetime) -> None:
        """Revokes the user's unused sign-in and Telegram links, keeping open sessions."""
        self._session.execute(
            update(AuthToken)
            .where(
                AuthToken.user_id == user_id,
                AuthToken.kind.in_((SIGN_IN_LINK, LINK)),
                AuthToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )

    # Invites

    def create_invite(self, created_by: User, *, lifetime: timedelta, now: datetime) -> str:
        code = new_secret()
        self._session.add(
            Invite(
                code_hash=hash_secret(code),
                created_by_id=created_by.id,
                created_at=now,
                expires_at=now + lifetime,
            )
        )
        self._session.flush()
        return code

    def use_up_invite(self, invite: Invite, user: User, *, now: datetime) -> bool:
        """Gives the invite to `user`; False when another sign-up took it first."""
        result = self._session.execute(
            update(Invite)
            .where(Invite.id == invite.id, Invite.used_at.is_(None))
            .values(used_by_id=user.id, used_at=now)
            .execution_options(synchronize_session=False)
        )
        used = (getattr(result, "rowcount", 0) or 0) == 1
        if used:
            invite.used_by_id, invite.used_at = user.id, now
        return used

    def find_open_invite(self, code: str, *, now: datetime) -> Invite | None:
        return self._session.scalar(
            select(Invite).where(
                Invite.code_hash == hash_secret(code),
                Invite.used_at.is_(None),
                Invite.expires_at > now,
            )
        )
