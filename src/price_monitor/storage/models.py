"""Database tables. Prices are stored as integer cents so no engine ever rounds them as floats.

Cents columns are BIGINT: a 32-bit INTEGER tops out at 21,474,836.47, which a car or an apartment
priced in COP, CLP or ARS easily passes. Schema changes go through Alembic (see migrations/)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from price_monitor.core.money import from_cents


def utcnow() -> datetime:
    # SQLite drops tz info, so every timestamp is stored as naive UTC to compare consistently.
    return datetime.now(UTC).replace(tzinfo=None)


# Named constraints let migrations drop or alter them on every engine, SQLite batch mode included.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    """Someone who tracks products. Their Telegram chat is where alerts go, and the bot signs
    them in to the dashboard; they can also sign in with Google (an OpenID Connect identity).
    Someone who signs up with Google has no chat until they connect the bot. The owner (an
    admin) may have no chat when Telegram is not configured; the CLI and an unprotected local
    dashboard act as them."""

    __tablename__ = "users"
    # One account per identity: the provider's own, never-reused ID for the person ("sub").
    __table_args__ = (UniqueConstraint("oidc_provider", "oidc_subject"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # A string, as the Bot API and PM_TELEGRAM_CHAT_ID write it; group chats are negative.
    telegram_chat_id: Mapped[str | None] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    # The sign-in identity, e.g. ("google", "1098..."). The email is shown to admins and to
    # the person, never used to match accounts: only the subject identifies someone.
    oidc_provider: Mapped[str | None] = mapped_column(String(20))
    oidc_subject: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320))
    is_admin: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Waiting for an admin to approve the sign-up (PM_REGISTRATION=approval). Pending users
    # can only connect their Telegram chat; everything else waits.
    is_pending: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Blocked users get no alerts and their messages and dashboard sessions are ignored.
    is_blocked: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class Product(Base):
    """A product page. Shared by everyone who tracks the same URL, so it is downloaded once
    per round however many people follow it; each one's target and pause live in their
    Subscription."""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(2000), unique=True)
    css_selector: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_checked_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(500))
    consecutive_failures: Mapped[int] = mapped_column(default=0)
    # Its price only shows up after running the page's JavaScript, so checks go straight to the
    # browser. Learned automatically the first time the browser finds a price the HTML lacked.
    needs_browser: Mapped[bool] = mapped_column(default=False, server_default=false())
    # The product photo from its page, sent with its Telegram messages; refreshed on each check.
    image_url: Mapped[str | None] = mapped_column(String(2000))
    # A price far from the usual one is first taken for a misread and kept here; if it
    # holds for a day it is the product's new price (see checker.NEW_PRICE_CONFIRMATION).
    suspect_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    suspect_currency: Mapped[str | None] = mapped_column(String(3))
    suspect_since: Mapped[datetime | None]
    # When such a price was accepted: comparisons leave out the prices from before it.
    baseline_since: Mapped[datetime | None]
    # Start of the current streak of failed checks; a long one pauses the product.
    failing_since: Mapped[datetime | None]

    observations: Mapped[list[PriceObservation]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )
    alerts: Mapped[list[Alert]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )
    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )


class Subscription(Base):
    """One user tracking one product, with that user's own target and pause."""

    __tablename__ = "subscriptions"
    __table_args__ = (UniqueConstraint("user_id", "product_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    target_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    # The target alert was sent and the price has stayed at or below the target since. Reset
    # when the price goes back above it or the target changes, so it alerts once per dip.
    target_notified: Mapped[bool] = mapped_column(default=False, server_default=false())
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    user: Mapped[User] = relationship(back_populates="subscriptions")
    product: Mapped[Product] = relationship(back_populates="subscriptions")

    @property
    def target_price(self) -> Decimal | None:
        return None if self.target_price_cents is None else from_cents(self.target_price_cents)


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        Index("ix_price_observations_product_id_observed_at", "product_id", "observed_at"),
        # For ProductRepository.summaries: every column it reads, so its GROUP BY is answered
        # from the index alone.
        Index("ix_price_observations_summary", "product_id", "currency", "price_cents", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    price_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str | None] = mapped_column(String(3))
    source: Mapped[str] = mapped_column(String(20))
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)

    product: Mapped[Product] = relationship(back_populates="observations")

    @property
    def price(self) -> Decimal:
        return from_cents(self.price_cents)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        Index("ix_alerts_delivered_at_created_at", "delivered_at", "created_at"),
        # For ProductRepository.delete_old_alerts: the daily delete of alerts over a year
        # old, without reading the whole table.
        Index("ix_alerts_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    # Who it is for: each user gets alerts on their own targets, in their own chat.
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    reasons: Mapped[str] = mapped_column(String(100))
    price_cents: Mapped[int] = mapped_column(BigInteger)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    delivered_at: Mapped[datetime | None]
    # Not delivered within the retry window; kept for the record, never sent.
    gave_up_at: Mapped[datetime | None]

    product: Mapped[Product] = relationship(back_populates="alerts")
    user: Mapped[User] = relationship()


class AuthToken(Base):
    """Dashboard sign-in. A "login" token is the one-time sign-in link the bot sends; using it
    opens a "session" token. A "link" token is the one-time code the dashboard shows someone
    signed in with Google, which they send to the bot to connect their Telegram chat. Only a
    SHA-256 of each token is stored, so a leaked database opens no sessions."""

    __tablename__ = "auth_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # login | session | link
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    # A sign-in link or link code once used, a session once signed out.
    revoked_at: Mapped[datetime | None]


class Invite(Base):
    """A one-time invitation to register with the bot. Stored hashed, like auth tokens."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    used_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    used_at: Mapped[datetime | None]


class ServiceStatus(Base):
    """A named moment one process leaves for the others: see storage/status.py."""

    __tablename__ = "service_status"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    at: Mapped[datetime]
