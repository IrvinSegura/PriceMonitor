"""Telegram commands: everyone manages their own products from their own chat.

Uses long polling (getUpdates), so the monitor needs no public address or webhook. A chat is
an account: the owner's chat (PM_TELEGRAM_CHAT_ID) is an admin, and other people register by
starting the bot: with an invite link from an admin, by asking for an admin's approval
(PM_REGISTRATION=approval) or freely (PM_REGISTRATION=open). People who signed up on the
dashboard with Google connect their chat with the "link-..." code the dashboard puts in its
"Connect Telegram" link. Anyone else who finds the bot is told it is private and otherwise
ignored.

Replies are written in PM_BOT_LANGUAGE: every text goes through `_` (see i18n.py) while a
command runs inside `use_language`.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from html import escape
from typing import Any, TypeVar

from sqlalchemy.orm import Session, sessionmaker

from price_monitor.core.alerts import AlertReason
from price_monitor.core.insights import InsightRules, PriceVerdict
from price_monitor.core.money import format_money
from price_monitor.i18n import gettext as _
from price_monitor.i18n import ngettext, translate_error, use_language
from price_monitor.scraping.errors import FetchError
from price_monitor.scraping.extractors import PriceNotFoundError
from price_monitor.scraping.scraper import PageSource
from price_monitor.services import accounts, products
from price_monitor.services.accounts import Account, LinkError, RegistrationError, RoleError
from price_monitor.services.checker import CheckResult, PriceChecker
from price_monitor.services.notifications import SendTo, notify_chats
from price_monitor.services.products import (
    InvalidInputError,
    add_product,
    parse_target_price,
    validate_url,
)
from price_monitor.services.rate_limit import DEFAULT_ADDS_PER_MINUTE, TOO_FAST, product_adds
from price_monitor.services.reports import build_report
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import (
    DuplicateProductError,
    ProductNotFoundError,
    ProductRepository,
)
from price_monitor.storage.users import UserNotFoundError, UserRepository
from price_monitor.telegram.api import POLL_SECONDS, TelegramApi, TelegramApiError

logger = logging.getLogger(__name__)

_MAX_BACKOFF_SECONDS = 60.0
# Commands that waited longer than this (the monitor was off) are not run: "/remove 3"
# typed yesterday may no longer be what the user wants.
_MAX_COMMAND_AGE_SECONDS = 600
# Telegram rejects longer messages.
_MAX_MESSAGE_LENGTH = 4000
_HISTORY_ROWS = 10
# Commands that download pages run in the background, so /list still answers meanwhile.
_BACKGROUND_COMMANDS = frozenset({"add", "check"})
_MAX_BACKGROUND_COMMANDS = 6
_MAX_BACKGROUND_COMMANDS_PER_CHAT = 2
# Someone without an account is answered at most this often, whatever they send.
_STRANGER_REPLY_SECONDS = 600.0

# Labels are English and translated where they are shown.
VERDICT_LABELS = {
    PriceVerdict.REAL_DISCOUNT: "✅ real discount",
    PriceVerdict.FAKE_DISCOUNT: "⚠️ fake discount",
    PriceVerdict.NORMAL: "usual price",
    PriceVerdict.INSUFFICIENT_HISTORY: "⏳ still learning its prices",
    PriceVerdict.SUSPICIOUS: "❗ suspicious price",
}
REASON_LABELS = {
    AlertReason.TARGET_REACHED: "target reached",
    AlertReason.PRICE_DROP: "price drop",
    AlertReason.LOWEST_EVER: "lowest ever",
    AlertReason.FAKE_DISCOUNT: "fake discount",
}

# Shown in Telegram's command menu, to everyone.
COMMANDS = {
    "list": "Your products and their prices",
    "add": "Track a product: /add URL [target]",
    "history": "Recent prices of a product: /history ID",
    "target": "Set or clear a target: /target ID 1299 | off",
    "check": "Check your prices now: /check [ID]",
    "pause": "Stop checking a product: /pause ID",
    "resume": "Resume checking a product: /resume ID",
    "remove": "Stop tracking a product: /remove ID",
    "login": "Sign in to the dashboard",
    "logout": "Sign out of the dashboard everywhere",
    "help": "What I can do",
}
# Only listed in /help for admins.
ADMIN_COMMANDS = {
    "invite": "One-time link for someone to register",
    "users": "Everyone with an account",
    "block": "Block a user: /block USER_ID",
    "unblock": "Unblock a user: /unblock USER_ID",
    "approve": "Let a sign-up request in: /approve USER_ID",
    "reject": "Turn a sign-up request down: /reject USER_ID",
}
# Words people may send to clear a target: /target 3 off.
_NO_TARGET = frozenset({"off", "none", "-", "no", "quitar", "ninguno"})
# Spanish too: the bot may speak Spanish (PM_BOT_LANGUAGE), and people answer in it.
_YES = frozenset({"yes", "si", "sí"})

_T = TypeVar("_T")
Reply = Callable[[str], Awaitable[None]]
Handler = Callable[[list[str], Reply, Account], Awaitable[None]]


@dataclass(frozen=True)
class Command:
    name: str
    args: list[str]


@dataclass(frozen=True)
class Chat:
    id: str
    type: str = "private"  # private | group | supergroup | channel
    name: str = ""


@dataclass(frozen=True)
class BotPolicy:
    registration: accounts.Registration = "invite"
    max_products_per_user: int = 50
    # PM_ADDS_PER_MINUTE: each add reads a store's page; admins are not limited.
    adds_per_minute: int = DEFAULT_ADDS_PER_MINUTE
    dashboard_url: str = "http://localhost:8501"
    # A full /check downloads every product of the user; admins are not limited.
    full_check_cooldown_seconds: float = 600.0
    # PM_BOT_LANGUAGE: what the bot writes in.
    language: str = "en"


def parse_command(text: str) -> Command | None:
    words = text.split()
    if not words or not words[0].startswith("/"):
        return None
    # In groups Telegram appends the bot's name: /list@my_price_bot
    name = words[0][1:].split("@", 1)[0].lower()
    return Command(name, words[1:])


class BotCommands:
    """What each command does, apart from Telegram, so it can be tested with plain text."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        source: PageSource,
        checker: PriceChecker,
        rules: InsightRules,
        policy: BotPolicy | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._source = source
        self._checker = checker
        self._rules = rules
        self._policy = policy or BotPolicy()
        self._clock = clock
        # Learned from getMe when the bot starts; invite links need it.
        self.bot_username: str | None = None
        # Messages other chats (admins about sign-up requests, people about their approval);
        # TelegramBot sets it. Without it those messages are not sent.
        self.send_to: SendTo | None = None
        self._last_full_check: dict[int, float] = {}
        self._stranger_replies: dict[str, float] = {}
        # Each add reads a store's page, maybe in a shared browser page: a few a minute.
        self._adds = product_adds(self._policy.adds_per_minute)
        self._handlers: dict[str, Handler] = {
            "start": self._help,
            "help": self._help,
            "list": self._list,
            "add": self._add,
            "history": self._history,
            "target": self._target,
            "check": self._check,
            "pause": self._pause,
            "resume": self._resume,
            "remove": self._remove,
            "login": self._sign_in,
            "logout": self._logout,
        }
        self._admin_handlers: dict[str, Handler] = {
            "invite": self._invite,
            "users": self._users,
            "block": self._block,
            "unblock": self._unblock,
            "approve": self._approve,
            "reject": self._reject,
        }

    @property
    def language(self) -> str:
        return self._policy.language

    async def _run_db(self, work: Callable[..., _T], /, *args: Any, **kwargs: Any) -> _T:
        """Runs synchronous database work in a worker thread: the checks, the other chats and
        (in `run`) the scheduler share this event loop. The language goes along with it."""
        return await asyncio.to_thread(work, *args, **kwargs)

    async def handle(self, text: str, reply: Reply, chat: Chat) -> None:
        with use_language(self._policy.language):
            await self._handle(text, reply, chat)

    async def _handle(self, text: str, reply: Reply, chat: Chat) -> None:
        command = parse_command(text)
        if (
            command is not None
            and command.name == "start"
            and command.args
            and accounts.is_link_code(command.args[0])
        ):
            # From the dashboard's "Connect Telegram" link, whether or not the chat has an
            # account yet.
            confirmed = len(command.args) == 2 and command.args[1].lower() in _YES
            await self._connect(command.args[0], reply, chat, confirmed=confirmed)
            return
        account = await self._run_db(accounts.account_for_chat, self._session_factory, chat.id)
        if account is None:
            await self._stranger(command, reply, chat)
            return
        if account.is_blocked:
            return
        if chat.type != "private":
            # Accounts belong to a chat, and every member of a group can write in it: in a
            # group, anyone could act as the account (an admin's included). Alerts still
            # arrive there; commands only work in a private chat.
            if command is not None:
                await reply(_("For your safety, send me commands in a private chat."))
            return
        if account.is_pending:
            await self._answer_stranger(
                chat,
                reply,
                _(
                    "Your account is waiting for an admin's approval. I'll tell you here when "
                    "it's ready."
                ),
            )
            return
        if command is None:
            await reply(_("Send /help to see what I can do."))
            return
        handler = self._handlers.get(command.name)
        if handler is None and account.is_admin:
            handler = self._admin_handlers.get(command.name)
        if handler is None:
            await reply(_("Unknown command /{name}. Send /help.", name=escape(command.name)))
            return
        try:
            await handler(command.args, reply, account)
        except (
            InvalidInputError,
            ProductNotFoundError,
            DuplicateProductError,
            UserNotFoundError,
            RoleError,
            FetchError,
            PriceNotFoundError,
        ) as exc:
            await reply(f"❌ {escape(translate_error(exc))}")

    # Registration

    async def _stranger(self, command: Command | None, reply: Reply, chat: Chat) -> None:
        if command is not None and command.name == "start":
            if chat.type != "private":
                await reply(_("To get an account, start me in a private chat."))
                return
            try:
                account = await self._run_db(
                    accounts.register,
                    self._session_factory,
                    chat_id=chat.id,
                    name=chat.name or f"User {chat.id}",
                    invite_code=command.args[0] if command.args else None,
                    registration=self._policy.registration,
                )
            except RegistrationError as exc:
                await self._answer_stranger(chat, reply, translate_error(exc))
                return
            logger.info("New user #%d registered from chat %s", account.id, chat.id)
            if account.is_pending:
                await self._request_approval(account, reply)
                return
            await reply(_("👋 Welcome, {name}! Your account is ready.", name=escape(account.name)))
            await self._help([], reply, account)
            return
        hint = {
            "open": "Send /start to create your account.",
            "approval": "Send /start to ask for an account.",
        }.get(self._policy.registration, "This bot is private. Ask its owner for an invite link.")
        await self._answer_stranger(chat, reply, _(hint))

    async def _connect(self, code: str, reply: Reply, chat: Chat, *, confirmed: bool) -> None:
        """Connects this chat to the account that showed the link code on the dashboard."""
        if chat.type != "private":
            await reply(_("To connect your account, start me in a private chat."))
            return
        existing = await self._run_db(accounts.account_for_chat, self._session_factory, chat.id)
        if existing is not None and existing.is_blocked:
            return
        try:
            connected = await self._run_db(
                accounts.connect_chat,
                self._session_factory,
                code,
                chat_id=chat.id,
                confirmed=confirmed,
            )
        except LinkError as exc:
            if existing is None:  # someone without an account is answered now and then
                await self._answer_stranger(chat, reply, f"❌ {translate_error(exc)}")
            else:
                await reply(f"❌ {escape(translate_error(exc))}")
            return
        account = connected.account
        if connected.new_chat and connected.verified:
            await reply(
                _(
                    "⚠️ This connects this chat to the dashboard account {who}: its alerts come "
                    "here, and this chat can change its products. Only do it if that account is "
                    "yours: someone may have sent you this link. To confirm, send:\n"
                    "<code>/start {code} yes</code>",
                    who=escape(connected.to_confirm or ""),
                    code=escape(code),
                )
            )
            return
        if connected.new_chat:
            await reply(
                _(
                    "⚠️ This connects this chat to the {provider} account “{who}”: its alerts "
                    "come here, and this chat can change its products. Its email was not "
                    "confirmed, so anyone could have that name. Only do it if that account is "
                    "yours: someone may have sent you this link. To confirm, send:\n"
                    "<code>/start {code} yes</code>",
                    provider=escape((connected.provider or "dashboard").capitalize()),
                    who=escape(connected.to_confirm or ""),
                    code=escape(code),
                )
            )
            return
        if connected.to_confirm is not None and connected.verified:
            await reply(
                _(
                    "⚠️ This lets {who} sign in to your account, see your products and change "
                    "them. Only do it if that is you: someone may have sent you this link. To "
                    "confirm, send:\n<code>/start {code} yes</code>",
                    who=escape(connected.to_confirm),
                    code=escape(code),
                )
            )
            return
        if connected.to_confirm is not None:
            await reply(
                _(
                    "⚠️ This lets the {provider} account “{who}” sign in to your account, see "
                    "your products and change them. Its email was not confirmed, so anyone "
                    "could have that name. Only do it if that is you: someone may have sent you "
                    "this link. To confirm, send:\n<code>/start {code} yes</code>",
                    provider=escape((connected.provider or "dashboard").capitalize()),
                    who=escape(connected.to_confirm),
                    code=escape(code),
                )
            )
            return
        who = escape(account.email or account.name)
        if connected.merged:
            logger.info("User #%d can now sign in with %s", account.id, account.provider)
            await reply(
                _(
                    "✅ {who} now signs in to your account. Go back to the dashboard: it opens "
                    "by itself.",
                    who=who,
                )
            )
            return
        logger.info("User #%d connected chat %s", account.id, chat.id)
        await reply(_("✅ Telegram is connected to your account ({who}).", who=who))
        if account.is_pending:
            # The admins were told when the account was made on the dashboard.
            await reply(
                _(
                    "🕓 An admin has to approve your account before you can use it. I'll tell "
                    "you here when they do."
                )
            )
            return
        await reply(_("Go back to the dashboard: it opens by itself. Here, send /help."))

    async def _request_approval(self, account: Account, reply: Reply) -> None:
        await reply(
            _(
                "🕓 An admin has to approve your account before you can use it. I'll tell you "
                "here when they do."
            )
        )
        who = escape(account.name) + (f" ({escape(account.email)})" if account.email else "")
        await self._send_to_all(
            await self._run_db(accounts.admin_chats, self._session_factory),
            _(
                "🆕 <b>Sign-up request</b>: #{id} {who}\n"
                "Let them in with /approve {id} or turn it down with /reject {id}.",
                id=account.id,
                who=who,
            ),
        )

    async def _send_to_all(self, chat_ids: list[str], text: str) -> None:
        if self.send_to is not None:
            await notify_chats(self.send_to, chat_ids, text, about="a sign-up or approval")

    async def _answer_stranger(self, chat: Chat, reply: Reply, text: str) -> None:
        # One answer now and then: someone flooding the bot never gets a flood back.
        last = self._stranger_replies.get(chat.id)
        if last is not None and self._clock() - last < _STRANGER_REPLY_SECONDS:
            return
        self._stranger_replies[chat.id] = self._clock()
        await reply(escape(text))

    # Everyone

    async def _help(self, _args: list[str], reply: Reply, account: Account) -> None:
        lines = ["<b>Price Monitor</b>"]
        lines += [f"/{name} - {escape(_(description))}" for name, description in COMMANDS.items()]
        if account.is_admin:
            lines.append(f"\n<b>{_('Admin')}</b>")
            lines += [
                f"/{name} - {escape(_(description))}"
                for name, description in ADMIN_COMMANDS.items()
            ]
        lines.append("\n" + _("For a CSS selector, use the dashboard (/login)."))
        await reply("\n".join(lines))

    async def _list(self, _args: list[str], reply: Reply, account: Account) -> None:
        await reply(await self._run_db(self._list_text, account))

    def _list_text(self, account: Account) -> str:
        with self._session_factory() as session:
            repository = ProductRepository(session)
            subscriptions = repository.subscriptions_of(account.id)
            if not subscriptions:
                return _("No products yet. Add one with /add URL [target].")
            summaries = repository.summaries(
                product_ids=[subscription.product_id for subscription in subscriptions]
            )
            blocks = []
            for subscription in subscriptions:
                product = subscription.product
                summary = summaries.get(product.id)
                currency = summary.last_currency if summary else None
                details = []
                if summary:
                    details.append(
                        _("lowest {price}", price=format_money(summary.lowest_price, currency))
                    )
                if subscription.target_price is not None:
                    details.append(
                        _("target {price}", price=format_money(subscription.target_price, currency))
                    )
                if not subscription.is_active:
                    details.append(_("⏸ paused"))
                elif product.last_error:
                    details.append(_("❗ failing x{count}", count=product.consecutive_failures))
                if product.needs_browser:
                    details.append(_("browser"))
                price = format_money(summary.last_price, currency) if summary else _("no price yet")
                blocks.append(
                    f"<b>#{product.id}</b> {escape(product.name[:80])}\n"
                    f"{price}" + (f" · {' · '.join(details)}" if details else "")
                )
        return "\n\n".join(blocks)

    async def _add(self, args: list[str], reply: Reply, account: Account) -> None:
        if not args or len(args) > 2:
            raise InvalidInputError("Send it as /add URL, or /add URL 1299 to set a target price")
        target_price = parse_target_price(args[1]) if len(args) == 2 else None
        validate_url(args[0])  # a typo costs no turn of the limit below
        if not account.is_admin and not self._adds.allow(account.id):
            raise InvalidInputError(TOO_FAST)
        await reply(_("Reading the product page..."))
        added = await add_product(
            self._session_factory,
            self._source,
            user_id=account.id,
            url=args[0],
            target_price=target_price,
            max_products=None if account.is_admin else self._policy.max_products_per_user,
        )
        lines = [_("✅ Tracking <b>#{id}</b> {name}", id=added.id, name=escape(added.name))]
        if added.extracted:
            via = added.extracted.source + (_(", with a browser") if added.rendered else "")
            price = format_money(added.extracted.price, added.extracted.currency)
            lines.append(
                _("Current price: <b>{price}</b> (found via {via})", price=price, via=escape(via))
            )
        if target_price is not None:
            currency = added.extracted.currency if added.extracted else None
            if added.target_already_met:
                lines.append(
                    _("It is already at or below that: you'll get the alert on the next check.")
                )
            else:
                money = format_money(target_price, currency)
                lines.append(_("I'll tell you when it reaches {price}.", price=money))
        await reply("\n".join(lines))

    async def _history(self, args: list[str], reply: Reply, account: Account) -> None:
        product_id = _product_id(args, "history")
        await reply(await self._run_db(self._history_text, account, product_id))

    def _history_text(self, account: Account, product_id: int) -> str:
        now = utcnow()
        with self._session_factory() as session:
            repository = ProductRepository(session)
            subscription = repository.get_subscription(account.id, product_id)
            product = subscription.product
            observations = repository.history(product_id, limit=_HISTORY_ROWS)
            report = build_report(repository, subscription, now=now, rules=self._rules, since=now)
            lines = [f"<b>#{product.id}</b> {escape(product.name)}"]
            assessment = report.assessment
            if assessment and assessment.reference_price is not None:
                below = assessment.percent_below_reference or 0
                lines.append(
                    _(
                        "Usual price {usual}, now {change}%: {verdict}",
                        usual=format_money(assessment.reference_price, report.currency),
                        change=f"{-below:+}",
                        verdict=_(VERDICT_LABELS[assessment.verdict]),
                    )
                )
            elif assessment:
                lines.append(_(VERDICT_LABELS[assessment.verdict]))
            if not observations:
                lines.append(_("No prices recorded yet."))
            lines.extend(
                f"{observation.observed_at:%Y-%m-%d %H:%M}  "
                f"{format_money(observation.price, observation.currency)}"
                for observation in observations
            )
            if product.last_error:
                lines.append(_("❗ Last error: {error}", error=escape(product.last_error)))
        lines.append(_("Times are UTC."))
        return "\n".join(lines)

    async def _target(self, args: list[str], reply: Reply, account: Account) -> None:
        if len(args) != 2:
            raise InvalidInputError("Send it as /target ID 1299, or /target ID off to clear it")
        product_id = _product_id(args[:1], "target")
        target_price = None if args[1].lower() in _NO_TARGET else parse_target_price(args[1])
        changed = await self._run_db(
            products.set_target,
            self._session_factory,
            user_id=account.id,
            product_id=product_id,
            target_price=target_price,
        )
        name, currency = changed.name, changed.currency
        if target_price is None:
            await reply(_("Target cleared for #{id} {name}.", id=product_id, name=escape(name)))
        else:
            text = _(
                "Target for #{id} {name} set to {price}.",
                id=product_id,
                name=escape(name),
                price=format_money(target_price, currency),
            )
            if changed.already_met:
                text += " " + _(products.ALREADY_MET)
            await reply(text)

    async def _check(self, args: list[str], reply: Reply, account: Account) -> None:
        if args:
            product_id = _product_id(args, "check")
            if self._checker.busy:
                await reply(_("A check is already running; I'll start yours when it ends."))
            result = await self._checker.check_one(product_id, user_id=account.id)
            await reply(_format_result(result, account.id))
            return
        if not account.is_admin:
            last = self._last_full_check.get(account.id)
            wait = (
                0.0
                if last is None
                else self._policy.full_check_cooldown_seconds - (self._clock() - last)
            )
            if wait > 0:
                await reply(
                    _(
                        "You checked everything a moment ago; try again in {minutes} min, or "
                        "check one product with /check ID.",
                        minutes=math.ceil(wait / 60),
                    )
                )
                return
            self._last_full_check[account.id] = self._clock()
        if self._checker.busy:
            await reply(_("A check is already running; I'll start yours when it ends."))
        await reply(_("Checking your active products..."))
        results = await self._checker.check_all(user_id=account.id)
        if not results:
            await reply(_("No active products to check."))
            return
        alerts = sum(1 for result in results if result.reasons_for(account.id))
        failures = [result for result in results if result.error]
        lines = [
            _(
                "Checked {count}: {alerts} with alerts, {failed} failed.",
                count=len(results),
                alerts=alerts,
                failed=len(failures),
            )
        ]
        lines += [_format_result(result, account.id) for result in failures]
        await reply("\n".join(lines))

    async def _pause(self, args: list[str], reply: Reply, account: Account) -> None:
        name = await self._set_active(account, _product_id(args, "pause"), active=False)
        await reply(
            _("⏸ Paused {name}. Its history is kept; /resume to continue.", name=escape(name))
        )

    async def _resume(self, args: list[str], reply: Reply, account: Account) -> None:
        name = await self._set_active(account, _product_id(args, "resume"), active=True)
        await reply(_("▶️ Resumed {name}.", name=escape(name)))

    async def _remove(self, args: list[str], reply: Reply, account: Account) -> None:
        product_id = _product_id(args[:1], "remove")
        confirmed = len(args) == 2 and args[1].lower() in _YES
        if not confirmed:
            found = await self._run_db(
                products.find_product,
                self._session_factory,
                user_id=account.id,
                product_id=product_id,
            )
            await reply(
                _(
                    "This stops tracking <b>{name}</b> and deletes your target and alerts "
                    "for it. To confirm, send /remove {id} yes",
                    name=escape(found.name),
                    id=product_id,
                )
            )
            return
        removed = await self._run_db(
            products.remove_product,
            self._session_factory,
            user_id=account.id,
            product_id=product_id,
        )
        name = removed.name
        await reply(_("🗑 Stopped tracking #{id} {name}.", id=product_id, name=escape(name)))

    async def _sign_in(self, _args: list[str], reply: Reply, account: Account) -> None:
        link = await self._run_db(
            accounts.create_sign_in_link, self._session_factory, account, self._policy.dashboard_url
        )
        minutes = int(accounts.SIGN_IN_LINK_LIFETIME.total_seconds() // 60)
        await reply(
            _(
                '🔐 <a href="{link}">Open the dashboard</a>\n'
                "The link works once, for {minutes} minutes. Don't share it: it signs in as you.",
                link=escape(link, quote=True),
                minutes=minutes,
            )
        )

    async def _logout(self, _args: list[str], reply: Reply, account: Account) -> None:
        count = await self._run_db(accounts.end_all_sessions, self._session_factory, account)
        await reply(
            ngettext(
                "Signed out of the dashboard ({count} session ended).",
                "Signed out of the dashboard ({count} sessions ended).",
                count,
            )
        )

    async def _set_active(self, account: Account, product_id: int, *, active: bool) -> str:
        changed = await self._run_db(
            products.set_active,
            self._session_factory,
            user_id=account.id,
            product_id=product_id,
            active=active,
        )
        return changed.name

    # Admins

    async def _invite(self, _args: list[str], reply: Reply, account: Account) -> None:
        code = await self._run_db(accounts.create_invite, self._session_factory, account)
        link = accounts.invite_link(self.bot_username, code)
        days = accounts.INVITE_LIFETIME.days
        await reply(
            _(
                "Send this to the person you're inviting. It works once, for {days} days:\n{link}",
                days=days,
                link=escape(link),
            )
        )

    async def _users(self, _args: list[str], reply: Reply, account: Account) -> None:
        await reply(await self._run_db(self._users_text))

    def _users_text(self) -> str:
        with self._session_factory() as session:
            users = UserRepository(session)
            counts = users.product_counts()
            lines = [f"<b>{_('Users')}</b>"]
            pending = False
            for user in users.list_users():
                tags = [ngettext("{count} product", "{count} products", counts.get(user.id, 0))]
                if user.is_admin:
                    tags.append(_("admin"))
                if user.email:
                    tags.append(escape(user.email))
                if user.telegram_chat_id is None:
                    tags.append(_("no Telegram yet"))
                if user.is_pending:
                    tags.append(_("🕓 waiting for approval"))
                    pending = True
                if user.is_blocked:
                    tags.append(_("⛔ blocked"))
                lines.append(f"#{user.id} {escape(user.name)} · {' · '.join(tags)}")
        if pending:
            lines.append(
                "\n" + _("Let someone in with /approve ID, or turn them down with /reject ID.")
            )
        return "\n".join(lines)

    async def _block(self, args: list[str], reply: Reply, account: Account) -> None:
        user_id = _user_id(args, "block")
        if user_id == account.id:
            raise InvalidInputError("You can't block yourself")
        blocked = await self._run_db(
            accounts.set_blocked, self._session_factory, user_id, blocked=True
        )
        await reply(
            _(
                "⛔ Blocked #{id} {name}: no alerts, commands or dashboard.",
                id=blocked.id,
                name=escape(blocked.name),
            )
        )

    async def _unblock(self, args: list[str], reply: Reply, account: Account) -> None:
        unblocked = await self._run_db(
            accounts.set_blocked, self._session_factory, _user_id(args, "unblock"), blocked=False
        )
        await reply(_("Unblocked #{id} {name}.", id=unblocked.id, name=escape(unblocked.name)))

    async def _approve(self, args: list[str], reply: Reply, account: Account) -> None:
        approved = await self._run_db(
            accounts.approve, self._session_factory, _user_id(args, "approve")
        )
        await reply(_("✅ Approved #{id} {name}.", id=approved.id, name=escape(approved.name)))
        if approved.chat_id:
            await self._send_to_all([approved.chat_id], _(accounts.APPROVED_MESSAGE))
        else:
            await reply(_("They haven't connected Telegram yet; the dashboard will ask them to."))

    async def _reject(self, args: list[str], reply: Reply, account: Account) -> None:
        rejected = await self._run_db(
            accounts.reject, self._session_factory, _user_id(args, "reject")
        )
        await reply(
            _(
                "Turned down #{id} {name}. /unblock {id} lets them in after all.",
                id=rejected.id,
                name=escape(rejected.name),
            )
        )
        if rejected.chat_id:
            await self._send_to_all([rejected.chat_id], _(accounts.REJECTED_MESSAGE))


class TelegramBot:
    def __init__(
        self,
        api: TelegramApi,
        commands: BotCommands,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._api = api
        self._commands = commands
        self._sleep = sleep
        self._clock = clock
        self._offset: int | None = None
        self._background: set[asyncio.Task[None]] = set()
        self._running_per_chat: Counter[str] = Counter()
        commands.send_to = self._send

    async def run(self) -> None:
        """Polls for commands until cancelled. Network and API errors back off and retry."""
        try:
            await self._poll_forever()
        finally:
            await self.cancel_background_commands()

    async def wait_for_background_commands(self) -> None:
        while self._background:
            await asyncio.gather(*self._background, return_exceptions=True)

    async def cancel_background_commands(self) -> None:
        for task in self._background:
            task.cancel()
        await asyncio.gather(*self._background, return_exceptions=True)

    async def _poll_forever(self) -> None:
        await self._introduce()
        failures = 0
        while True:
            try:
                await self.poll_once()
            except TelegramApiError as exc:
                failures += 1
                delay = exc.retry_after or min(2.0**failures, _MAX_BACKOFF_SECONDS)
                if exc.status == 409:
                    logger.warning(
                        "Another process is reading this bot's commands (only one can); "
                        "retrying in %.0fs",
                        delay,
                    )
                else:
                    logger.warning("Telegram polling failed: %s; retrying in %.0fs", exc, delay)
                await self._sleep(delay)
            except Exception:
                # Never let the bot die silently while price checks keep running.
                failures += 1
                logger.exception("Unexpected error in the Telegram bot")
                await self._sleep(min(2.0**failures, _MAX_BACKOFF_SECONDS))
            else:
                failures = 0

    async def poll_once(self, *, wait_seconds: int = POLL_SECONDS) -> None:
        """One getUpdates call; Telegram holds it open up to `wait_seconds` for new messages."""
        params: dict[str, Any] = {"timeout": wait_seconds, "allowed_updates": ["message"]}
        if self._offset is not None:
            params["offset"] = self._offset
        updates = await self._api.call("getUpdates", **params)
        for update in updates:
            # Moving the offset first acknowledges the update even if handling it fails,
            # so one bad message is never retried forever.
            self._offset = update["update_id"] + 1
            # Background commands copy this context, so they answer in the same language.
            with use_language(self._commands.language):
                await self._handle_update(update)

    async def _handle_update(self, update: dict) -> None:
        message = update.get("message") or {}
        text = message.get("text")
        raw_chat = message.get("chat") or {}
        if not text or "id" not in raw_chat:
            return
        chat = Chat(
            id=str(raw_chat["id"]),
            type=str(raw_chat.get("type", "private")),
            name=str(
                raw_chat.get("first_name")
                or raw_chat.get("title")
                or raw_chat.get("username")
                or ""
            )[:100],
        )

        async def reply(reply_text: str) -> None:
            await self._send(chat.id, reply_text)

        age = self._clock() - message.get("date", 0)
        if age > _MAX_COMMAND_AGE_SECONDS:
            ago = timedelta(seconds=int(age))
            await reply(
                _(
                    "Skipped <code>{command}</code>: it was sent {ago} ago, while the monitor "
                    "was offline. Send it again if you still want it.",
                    command=escape(text[:100]),
                    ago=ago,
                )
            )
            return

        command = parse_command(text)
        if command is None or command.name not in _BACKGROUND_COMMANDS:
            await self._run_command(text, reply, chat)
            return
        if (
            len(self._background) >= _MAX_BACKGROUND_COMMANDS
            or self._running_per_chat[chat.id] >= _MAX_BACKGROUND_COMMANDS_PER_CHAT
        ):
            await reply(_("I'm still busy with your previous commands; send it again in a moment."))
            return
        self._running_per_chat[chat.id] += 1
        task = asyncio.create_task(self._run_command(text, reply, chat))
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        task.add_done_callback(lambda _task: self._finished(chat.id))

    def _finished(self, chat_id: str) -> None:
        self._running_per_chat[chat_id] -= 1
        if self._running_per_chat[chat_id] <= 0:
            del self._running_per_chat[chat_id]

    async def _run_command(self, text: str, reply: Reply, chat: Chat) -> None:
        try:
            await self._commands.handle(text, reply, chat)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Command %r failed", text[:100])
            await reply(_("Something went wrong running that command; the details are in the log."))

    async def _send(self, chat_id: str, text: str) -> None:
        for chunk in split_message(text):
            try:
                await self._api.send_message(chat_id, chunk)
            except TelegramApiError as exc:
                logger.warning("Could not send a reply: %s", exc)
                return

    async def _introduce(self) -> None:
        """Learns the bot's username (for invite links) and registers the command menu."""
        try:
            me = await self._api.call("getMe")
            self._commands.bot_username = me.get("username") if isinstance(me, dict) else None
        except TelegramApiError as exc:
            logger.info("Could not read the bot's username: %s", exc)
        with use_language(self._commands.language):
            commands = [
                {"command": name, "description": _(text)} for name, text in COMMANDS.items()
            ]
        try:
            await self._api.call("setMyCommands", commands=commands)
        except TelegramApiError as exc:
            logger.info("Could not register the command menu: %s", exc)


def split_message(text: str, limit: int = _MAX_MESSAGE_LENGTH) -> list[str]:
    """Splits on line breaks so HTML tags, which never span lines here, stay intact."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:  # a single huge line; rare, cut it hard
            chunks.append(line[:limit])
            line = line[limit:]
        if current and len(current) + 1 + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks or [""]


def _product_id(args: list[str], command: str) -> int:
    if len(args) != 1 or not args[0].lstrip("#").isdigit():
        raise InvalidInputError("Send it as /{command} ID, with the ID from /list", command=command)
    return int(args[0].lstrip("#"))


def _user_id(args: list[str], command: str) -> int:
    if len(args) != 1 or not args[0].lstrip("#").isdigit():
        raise InvalidInputError(
            "Send it as /{command} USER_ID, with the ID from /users", command=command
        )
    return int(args[0].lstrip("#"))


def _format_result(result: CheckResult, user_id: int) -> str:
    name = f"#{result.product_id} {escape(result.product_name[:60])}"
    if result.error:
        return f"❗ {name}: {escape(translate_error(result.error))}"
    price = format_money(result.price, result.currency) if result.price is not None else "-"
    reasons = result.reasons_for(user_id)
    if reasons:
        labels = ", ".join(_(REASON_LABELS[reason]) for reason in reasons)
        return _(
            "🔔 {name}: {price} ({reasons}; alert sent)", name=name, price=price, reasons=labels
        )
    return _("{name}: {price}, nothing worth an alert", name=name, price=price)
