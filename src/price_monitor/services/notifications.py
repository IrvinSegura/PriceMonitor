"""Alert delivery: Telegram when configured, the console otherwise."""

import html
import logging
import re
import sys
from collections.abc import Awaitable, Callable, Iterable
from typing import Protocol

import httpx

from price_monitor.config import Settings
from price_monitor.telegram.api import CAPTION_LIMIT, TelegramApi, TelegramApiError

logger = logging.getLogger(__name__)

_HTML_TAG = re.compile(r"<[^>]+>")


class NotificationError(Exception):
    pass


# Sends one Telegram message: (chat id, HTML text). Raises when Telegram does not take it.
SendTo = Callable[[str, str], Awaitable[None]]


async def notify_chats(send: SendTo, chat_ids: Iterable[str], text: str, *, about: str) -> int:
    """Sends `text` to each chat and returns how many took it. A chat that fails (Telegram
    down, the bot blocked there) is logged and never keeps the message from the others."""
    delivered = 0
    for chat_id in chat_ids:
        try:
            await send(chat_id, text)
        except Exception:
            logger.warning("Could not tell chat %s about %s", chat_id, about, exc_info=True)
        else:
            delivered += 1
    return delivered


class Notifier(Protocol):
    async def send(
        self, text: str, *, chat_id: str | None = None, image: str | None = None
    ) -> None:
        """Sends to `chat_id`, or to the owner's chat (PM_TELEGRAM_CHAT_ID) without one.

        With `image` (the product photo's URL) the text goes as the photo's caption when
        it fits; it is never lost to a photo Telegram cannot fetch."""
        ...


def _plain(text: str) -> str:
    return html.unescape(_HTML_TAG.sub("", text))


def _fits_caption(text: str) -> bool:
    # Telegram counts UTF-16 code units: an emoji is two.
    return len(_plain(text).encode("utf-16-le")) // 2 <= CAPTION_LIMIT


class TelegramNotifier:
    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._timeout = timeout_seconds
        self._transport = transport

    async def send(
        self, text: str, *, chat_id: str | None = None, image: str | None = None
    ) -> None:
        chat = chat_id or self._chat_id
        # A short-lived client per alert: alerts are rare and this needs no shutdown hook.
        async with TelegramApi(
            self._bot_token, timeout_seconds=self._timeout, transport=self._transport
        ) as api:
            try:
                if image and _fits_caption(text):
                    try:
                        await api.send_photo(chat, image, text)
                        return
                    except TelegramApiError as exc:
                        # No answer from Telegram: the photo may have arrived, and sending the
                        # text too could say it twice. The caller retries the whole message.
                        if exc.status is None:
                            raise
                        # Telegram answered: usually a photo it could not download or read.
                        logger.info("Sending without the photo (%s): %s", image, exc)
                await api.send_message(chat, text)
            except TelegramApiError as exc:
                raise NotificationError(f"Telegram did not take the alert: {exc}") from None


class ConsoleNotifier:
    async def send(
        self, text: str, *, chat_id: str | None = None, image: str | None = None
    ) -> None:
        plain = _plain(text) + (f"\n{image}" if image else "")
        # Legacy Windows consoles (cp1252) cannot print emoji; replace them instead of crashing.
        encoding = sys.stdout.encoding or "utf-8"
        print(plain.encode(encoding, errors="replace").decode(encoding), end="\n\n", flush=True)


def build_notifier(settings: Settings) -> Notifier:
    if settings.telegram_enabled:
        return TelegramNotifier(settings.telegram_bot_token or "", settings.telegram_chat_id or "")
    return ConsoleNotifier()
