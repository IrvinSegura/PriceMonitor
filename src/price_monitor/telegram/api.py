"""Minimal Telegram Bot API client, shared by the alert notifier and the command bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org/bot{token}/"
# Telegram keeps a long poll open this long when there is nothing new.
POLL_SECONDS = 50
# Waits Telegram asks for (HTTP 429) up to this long are honored right away; longer ones fail
# and the caller retries later (the checker on its next round).
_MAX_RETRY_AFTER_SECONDS = 30.0
_MAX_SEND_ATTEMPTS = 3
# A photo's caption holds this many characters of visible text; a message, 4096.
CAPTION_LIMIT = 1024


class TelegramApiError(Exception):
    def __init__(
        self, message: str, *, status: int | None = None, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class TelegramApi:
    def __init__(
        self,
        bot_token: str,
        *,
        timeout_seconds: float = POLL_SECONDS + 15,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._base_url = API_URL.format(token=bot_token)
        # Longer than a long poll by default, or every idle poll would end in a timeout error.
        self._client = httpx.AsyncClient(timeout=timeout_seconds, transport=transport)
        self._sleep = sleep

    async def __aenter__(self) -> TelegramApi:
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def call(self, method: str, **params: Any) -> Any:
        try:
            response = await self._client.post(self._base_url + method, json=params)
        except httpx.HTTPError as exc:
            # The exception text includes the request URL, which contains the bot token.
            raise TelegramApiError(f"{method} failed ({type(exc).__name__})") from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.is_success and data.get("ok"):
            return data.get("result")
        parameters = data.get("parameters") or {}
        raise TelegramApiError(
            f"{method}: HTTP {response.status_code} {data.get('description', '')}".strip(),
            status=response.status_code,
            retry_after=parameters.get("retry_after"),
        )

    async def send_message(self, chat_id: str, text: str) -> None:
        """Sends an HTML message, waiting out short "too many requests" limits."""
        await self._send(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            link_preview_options={"is_disabled": True},
        )

    async def send_photo(self, chat_id: str, photo_url: str, caption: str) -> None:
        """Sends the photo at `photo_url` (Telegram downloads it) with an HTML caption of at
        most CAPTION_LIMIT characters."""
        await self._send(
            "sendPhoto", chat_id=chat_id, photo=photo_url, caption=caption, parse_mode="HTML"
        )

    async def _send(self, method: str, **params: Any) -> None:
        for attempt in range(1, _MAX_SEND_ATTEMPTS + 1):
            try:
                await self.call(method, **params)
                return
            except TelegramApiError as exc:
                wait = exc.retry_after
                if (
                    exc.status != 429
                    or wait is None
                    or wait > _MAX_RETRY_AFTER_SECONDS
                    or attempt == _MAX_SEND_ATTEMPTS
                ):
                    raise
                logger.info("Telegram asked to slow down; sending again in %ss", wait)
                await self._sleep(wait)


async def fetch_bot_username(bot_token: str) -> str | None:
    """The bot's @username (without the @), for t.me links; None when Telegram can't say."""
    try:
        async with TelegramApi(bot_token, timeout_seconds=15) as api:
            me = await api.call("getMe")
    except TelegramApiError:
        return None
    username = me.get("username") if isinstance(me, dict) else None
    return username if isinstance(username, str) else None
