import json

import httpx
import pytest

from price_monitor.config import Settings
from price_monitor.services.notifications import (
    ConsoleNotifier,
    NotificationError,
    TelegramNotifier,
    build_notifier,
)

TOKEN = "123456:SECRET-TOKEN"


async def test_telegram_notifier_sends_html_to_the_chat() -> None:
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {}})

    notifier = TelegramNotifier(TOKEN, "42", transport=httpx.MockTransport(handler))
    await notifier.send("<b>Drop</b>")

    [message] = sent
    assert (message["chat_id"], message["text"], message["parse_mode"]) == (
        "42",
        "<b>Drop</b>",
        "HTML",
    )


async def test_telegram_rejection_is_a_notification_error_without_the_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})

    notifier = TelegramNotifier(TOKEN, "42", transport=httpx.MockTransport(handler))
    with pytest.raises(NotificationError, match="chat not found") as caught:
        await notifier.send("hi")

    assert "SECRET" not in str(caught.value)


async def test_console_notifier_prints_plain_text(capsys) -> None:
    await ConsoleNotifier().send("<b>Laptop</b> &amp; mouse")

    assert capsys.readouterr().out == "Laptop & mouse\n\n"


def test_telegram_is_used_only_when_fully_configured() -> None:
    telegram = Settings(telegram_bot_token=TOKEN, telegram_chat_id="42")
    half = Settings(telegram_bot_token=TOKEN, telegram_chat_id="")

    assert isinstance(build_notifier(telegram), TelegramNotifier)
    assert isinstance(build_notifier(half), ConsoleNotifier)


PHOTO = "https://cdn.store.example/laptop.jpg"


def telegram(answer):
    """A Telegram that records each call as (method, params) and answers with `answer`."""
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append((method, json.loads(request.content)))
        return answer(method)

    return calls, httpx.MockTransport(handler)


def ok(_method: str) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": {}})


async def test_the_product_photo_goes_with_the_message_as_its_caption() -> None:
    calls, transport = telegram(ok)

    await TelegramNotifier(TOKEN, "42", transport=transport).send("<b>Drop</b>", image=PHOTO)

    [(method, params)] = calls
    assert method == "sendPhoto"
    assert (params["photo"], params["caption"], params["parse_mode"]) == (
        PHOTO,
        "<b>Drop</b>",
        "HTML",
    )


async def test_a_photo_telegram_cannot_fetch_still_delivers_the_text() -> None:
    def answer(method: str) -> httpx.Response:
        if method == "sendPhoto":
            return httpx.Response(
                400,
                json={"ok": False, "description": "Bad Request: failed to get HTTP URL content"},
            )
        return ok(method)

    calls, transport = telegram(answer)

    await TelegramNotifier(TOKEN, "42", transport=transport).send("<b>Drop</b>", image=PHOTO)

    assert [method for method, _ in calls] == ["sendPhoto", "sendMessage"]
    assert calls[1][1]["text"] == "<b>Drop</b>"


async def test_text_too_long_for_a_caption_goes_without_the_photo() -> None:
    calls, transport = telegram(ok)
    long_text = "<b>Drop</b> " + "x" * 1100

    await TelegramNotifier(TOKEN, "42", transport=transport).send(long_text, image=PHOTO)

    assert [method for method, _ in calls] == ["sendMessage"]


async def test_no_answer_to_the_photo_is_not_followed_by_the_text() -> None:
    # It may have arrived: the caller retries the whole message instead of sending it twice.
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path.rsplit("/", 1)[-1])
        raise httpx.ConnectTimeout("timed out")

    notifier = TelegramNotifier(TOKEN, "42", transport=httpx.MockTransport(handler))
    with pytest.raises(NotificationError):
        await notifier.send("hi", image=PHOTO)
    assert calls == ["sendPhoto"]


async def test_console_notifier_prints_the_photo_address(capsys) -> None:
    await ConsoleNotifier().send("<b>Drop</b>", image=PHOTO)

    assert capsys.readouterr().out == f"Drop\n{PHOTO}\n\n"


async def test_one_chat_failing_does_not_keep_the_message_from_the_others() -> None:
    from price_monitor.services.notifications import notify_chats

    tried: list[str] = []

    async def send(chat_id: str, _text: str) -> None:
        tried.append(chat_id)
        if chat_id == "2":
            raise RuntimeError("the bot was blocked in this chat")

    delivered = await notify_chats(send, ["1", "2", "3"], "Hello", about="a test")

    assert tried == ["1", "2", "3"] and delivered == 2
