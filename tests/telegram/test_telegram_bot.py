import asyncio
import json
from decimal import Decimal

import httpx
import pytest

from fakes import FakeNotifier, FakePageSource, product_page, track
from price_monitor.core.insights import InsightRules
from price_monitor.services import accounts
from price_monitor.services.checker import PriceChecker
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.users import UserRepository
from price_monitor.telegram.api import TelegramApi, TelegramApiError
from price_monitor.telegram.bot import (
    BotCommands,
    BotPolicy,
    Chat,
    TelegramBot,
    parse_command,
    split_message,
)

URL = "https://store.example/p/1"
CHAT_ID = "4242"  # the owner's chat (PM_TELEGRAM_CHAT_ID)
ANA = "200"
TOKEN = "123456:SECRET-TOKEN"
NOW = 1_800_000_000.0


@pytest.fixture
def source() -> FakePageSource:
    source = FakePageSource()
    source.pages[URL] = product_page("18000")
    return source


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def commands(session_factory, source, clock) -> BotCommands:
    accounts.ensure_owner(session_factory, CHAT_ID)
    checker = PriceChecker(session_factory, source, FakeNotifier(), rules=InsightRules())
    policy = BotPolicy(dashboard_url="https://dash.example")
    return BotCommands(session_factory, source, checker, InsightRules(), policy, clock=clock)


@pytest.fixture
def ana(session_factory) -> accounts.Account:
    """A regular user, registered from chat 200."""
    return accounts.register(
        session_factory, chat_id=ANA, name="Ana", invite_code=None, registration="open"
    )


async def run(
    commands: BotCommands, text: str, *, chat: str = CHAT_ID, kind: str = "private"
) -> str:
    replies: list[str] = []

    async def reply(message: str) -> None:
        replies.append(message)

    await commands.handle(text, reply, Chat(chat, kind, "Ana" if chat == ANA else ""))
    return "\n---\n".join(replies)


# Parsing


def test_parse_command_handles_bot_mentions_and_arguments() -> None:
    command = parse_command("/Add@my_price_bot https://x.example 1299")
    assert command is not None
    assert (command.name, command.args) == ("add", ["https://x.example", "1299"])
    assert parse_command("hello") is None
    assert parse_command("") is None


def test_split_message_keeps_lines_whole() -> None:
    text = "\n".join(f"line {i:03}" for i in range(100))
    chunks = split_message(text, limit=100)
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert "\n".join(chunks) == text
    assert split_message("x" * 250, limit=100) == ["x" * 100, "x" * 100, "x" * 50]


# Commands


async def test_add_list_and_history(commands, session_factory) -> None:
    reply = await run(commands, f"/add {URL} 15000")
    assert "Reading the product page" in reply
    assert "Tracking <b>#1</b> Laptop" in reply
    assert "18,000.00 MXN" in reply and "15,000.00 MXN" in reply

    listing = await run(commands, "/list")
    assert "<b>#1</b> Laptop" in listing and "target 15,000.00 MXN" in listing

    history = await run(commands, "/history 1")
    assert "18,000.00 MXN" in history and "still learning" in history


async def test_add_rejects_duplicates_without_downloading_again(commands, source) -> None:
    await run(commands, f"/add {URL}")
    fetches = len(source.calls)

    reply = await run(commands, f"/add {URL}")

    assert "❌ You already track #1" in reply
    assert len(source.calls) == fetches


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("/add", "Send it as /add URL"),
        ("/add ftp://store.example/x", "must start with http"),
        (f"/add {URL} cheap", "not a valid amount"),
        ("/pause", "Send it as /pause ID"),
        ("/pause abc", "Send it as /pause ID"),
        ("/history 99", "No product with id 99"),
        ("/target 1", "Send it as /target ID"),
    ],
)
async def test_bad_input_gets_a_helpful_answer(commands, text, error) -> None:
    assert error in await run(commands, text)


async def test_unknown_commands_and_plain_text(commands) -> None:
    assert "Unknown command /dance" in await run(commands, "/dance")
    assert "/help" in await run(commands, "hi bot")
    assert "/add" in await run(commands, "/start")


async def test_product_names_are_escaped(commands, source) -> None:
    source.pages[URL] = product_page("100", name="<b>Cheap</b> & good")
    await run(commands, f"/add {URL}")

    listing = await run(commands, "/list")

    assert "&lt;b&gt;Cheap&lt;/b&gt; &amp; good" in listing


async def test_target_pause_resume(commands, session_factory) -> None:
    await run(commands, f"/add {URL}")

    assert "set to 9,999.00" in await run(commands, "/target 1 9999")
    with session_factory() as session:
        subscription = ProductRepository(session).get_subscription(1, 1)
        assert subscription.target_price == Decimal("9999.00")
    assert "Target cleared" in await run(commands, "/target 1 off")

    assert "Paused" in await run(commands, "/pause #1")
    assert "paused" in await run(commands, "/list")
    assert "Resumed" in await run(commands, "/resume 1")
    with session_factory() as session:
        subscription = ProductRepository(session).get_subscription(1, 1)
        assert subscription.is_active and subscription.target_price is None


async def test_remove_asks_for_confirmation(commands, session_factory) -> None:
    await run(commands, f"/add {URL}")

    reply = await run(commands, "/remove 1")
    assert "stops tracking" in reply and "/remove 1 yes" in reply
    with session_factory() as session:
        assert ProductRepository(session).find(1) is not None

    assert "Stopped tracking #1" in await run(commands, "/remove 1 yes")
    with session_factory() as session:
        assert ProductRepository(session).find(1) is None  # nobody else tracked it


async def test_check_reports_results(commands, source) -> None:
    await run(commands, f"/add {URL} 15000")
    source.pages[URL] = product_page("14000")

    reply = await run(commands, "/check")

    assert "Checked 1: 1 with alerts, 0 failed" in reply
    source.pages[URL] = product_page("14000")
    assert "nothing worth an alert" in await run(commands, "/check 1")


# Checker lock


async def test_scheduled_round_and_check_command_never_overlap(session_factory) -> None:
    active = 0
    most_active = 0

    class SlowSource(FakePageSource):
        async def fetch(self, url: str) -> str:
            nonlocal active, most_active
            active += 1
            most_active = max(most_active, active)
            await asyncio.sleep(0.05)
            active -= 1
            return product_page("100")

    source = SlowSource()
    with session_factory.begin() as session:
        track(session, url=URL)
    checker = PriceChecker(session_factory, source, FakeNotifier(), rules=InsightRules())

    round_task = asyncio.create_task(checker.check_all())
    await asyncio.sleep(0.01)
    assert checker.busy
    await checker.check_one(1)
    await round_task

    assert most_active == 1


# Telegram transport


class FakeTelegram:
    """Answers the Bot API like Telegram does and records what the bot sent."""

    def __init__(self) -> None:
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.calls: list[str] = []
        self.fail_with: httpx.Response | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        self.calls.append(method)
        body = json.loads(request.content or b"{}")
        if self.fail_with is not None and method == "getUpdates":
            return self.fail_with
        if method == "getUpdates":
            offset = body.get("offset", 0)
            pending = [u for u in self.updates if u["update_id"] >= offset]
            return httpx.Response(200, json={"ok": True, "result": pending})
        if method == "sendMessage":
            self.sent.append(body)
        return httpx.Response(200, json={"ok": True, "result": True})

    def message(
        self, text: str, *, chat_id: str = CHAT_ID, age: float = 5, kind: str = "private"
    ) -> None:
        chat = {"id": int(chat_id), "type": kind, "first_name": "Ana"}
        self.updates.append(
            {
                "update_id": len(self.updates) + 100,
                "message": {"chat": chat, "date": int(NOW - age), "text": text},
            }
        )


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def bot(telegram, commands) -> TelegramBot:
    api = TelegramApi(TOKEN, transport=httpx.MockTransport(telegram.handler))
    return TelegramBot(api, commands, clock=lambda: NOW)


async def test_answers_the_configured_chat(bot, telegram) -> None:
    telegram.message("/help")

    await bot.poll_once(wait_seconds=0)

    [reply] = telegram.sent
    assert reply["chat_id"] == CHAT_ID and reply["parse_mode"] == "HTML"
    assert "/list" in reply["text"]


async def test_strangers_are_told_once_that_the_bot_is_private(
    bot, telegram, session_factory
) -> None:
    telegram.message(f"/add {URL}", chat_id="666")
    telegram.message("/list", chat_id="666")

    await bot.poll_once(wait_seconds=0)

    [reply] = telegram.sent  # one answer, not one per message
    assert reply["chat_id"] == "666" and "invite link" in reply["text"]
    with session_factory() as session:
        assert ProductRepository(session).list_products() == []


async def test_skips_commands_sent_while_offline(bot, telegram, session_factory) -> None:
    telegram.message("/remove 1 yes", age=3 * 3600)

    await bot.poll_once(wait_seconds=0)

    [reply] = telegram.sent
    assert "Skipped" in reply["text"] and "3:00:00 ago" in reply["text"]


async def test_each_update_is_handled_once(bot, telegram) -> None:
    telegram.message("/help")
    await bot.poll_once(wait_seconds=0)
    await bot.poll_once(wait_seconds=0)

    assert len(telegram.sent) == 1


async def test_a_crashing_command_is_reported_and_acknowledged(bot, telegram, commands) -> None:
    async def explode(_args, _reply, _account) -> None:
        raise RuntimeError("boom")

    commands._handlers["list"] = explode
    telegram.message("/list")

    await bot.poll_once(wait_seconds=0)
    await bot.poll_once(wait_seconds=0)

    assert [m["text"] for m in telegram.sent] == [
        "Something went wrong running that command; the details are in the log."
    ]


async def test_polling_backs_off_on_errors(commands, telegram) -> None:
    telegram.fail_with = httpx.Response(
        429,
        json={"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 7}},
    )
    delays: list[float] = []

    class Stop(Exception):
        pass

    async def sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == 2:
            raise Stop

    api = TelegramApi(TOKEN, transport=httpx.MockTransport(telegram.handler))
    bot = TelegramBot(api, commands, sleep=sleep, clock=lambda: NOW)
    with pytest.raises(Stop):
        await bot.run()

    assert telegram.calls[:2] == ["getMe", "setMyCommands"]
    assert delays == [7, 7]


async def test_errors_never_contain_the_bot_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    api = TelegramApi(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(TelegramApiError) as caught:
        await api.call("getUpdates")

    assert "SECRET" not in str(caught.value)
    # The original httpx error carries the request URL; tracebacks must not show it.
    assert caught.value.__suppress_context__


class GatedPageSource(FakePageSource):
    """Downloads wait until the test opens the gate, like a slow store."""

    def __init__(self) -> None:
        super().__init__({URL: product_page("18000")})
        self.gate = asyncio.Event()

    async def fetch(self, url: str) -> str:
        await self.gate.wait()
        return await super().fetch(url)


@pytest.fixture
def slow_bot(session_factory, telegram) -> tuple[TelegramBot, GatedPageSource]:
    accounts.ensure_owner(session_factory, CHAT_ID)
    source = GatedPageSource()
    checker = PriceChecker(session_factory, source, FakeNotifier(), rules=InsightRules())
    commands = BotCommands(session_factory, source, checker, InsightRules())
    api = TelegramApi(TOKEN, transport=httpx.MockTransport(telegram.handler))
    return TelegramBot(api, commands, clock=lambda: NOW), source


async def test_a_slow_add_does_not_block_other_commands(slow_bot, telegram) -> None:
    bot, source = slow_bot
    telegram.message(f"/add {URL}")
    telegram.message("/list")

    await bot.poll_once(wait_seconds=0)
    for _ in range(100):  # the /add runs in the background: give it its first reply
        if len(telegram.sent) >= 2:
            break
        await asyncio.sleep(0.01)

    texts = [m["text"] for m in telegram.sent]
    assert "Reading the product page..." in texts
    assert any(t.startswith("No products") for t in texts)  # /list answered while /add waits
    assert not any("Tracking" in t for t in texts)

    source.gate.set()
    await bot.wait_for_background_commands()
    assert "Tracking" in telegram.sent[-1]["text"]


async def test_background_commands_stop_with_the_bot(slow_bot, telegram) -> None:
    bot, _source = slow_bot
    telegram.message(f"/add {URL}")
    telegram.message("/check")
    telegram.message("/check 1")
    telegram.message(f"/add {URL}?again")

    await bot.poll_once(wait_seconds=0)
    await asyncio.sleep(0)

    assert any("still busy" in m["text"] for m in telegram.sent)  # at most 2 per chat
    await bot.cancel_background_commands()
    await bot.wait_for_background_commands()


# Accounts


async def test_an_invite_gets_someone_an_account_once(commands, session_factory) -> None:
    reply = await run(commands, "/invite")
    code = reply.split("/start ")[1].split()[0]  # no bot username known: a /start command

    welcome = await run(commands, f"/start {code}", chat=ANA)
    assert "Welcome, Ana" in welcome and "/add" in welcome
    assert "No products yet" in await run(commands, "/list", chat=ANA)

    assert "already used or it expired" in await run(commands, f"/start {code}", chat="300")
    with session_factory() as session:
        assert UserRepository(session).find_by_chat("300") is None


async def test_invite_links_use_the_bot_username(commands) -> None:
    commands.bot_username = "my_price_bot"

    assert "https://t.me/my_price_bot?start=" in await run(commands, "/invite")


async def test_open_registration_needs_no_invite(commands, session_factory) -> None:
    commands._policy = BotPolicy(registration="open")

    assert "Welcome" in await run(commands, "/start", chat="300")
    assert "To get an account" in await run(commands, "/start", chat="301", kind="group")
    with session_factory() as session:
        assert UserRepository(session).find_by_chat("301") is None


async def test_admin_commands_are_for_admins_only(commands, ana) -> None:
    assert "Unknown command /invite" in await run(commands, "/invite", chat=ANA)
    assert "Unknown command /users" in await run(commands, "/users", chat=ANA)
    assert "/invite" not in await run(commands, "/help", chat=ANA)
    assert "/invite" in await run(commands, "/help")


async def test_block_and_unblock(commands, ana) -> None:
    listing = await run(commands, "/users")
    assert "#1 Owner" in listing and "admin" in listing and f"#{ana.id} Ana" in listing

    assert "Blocked" in await run(commands, f"/block {ana.id}")
    assert await run(commands, "/list", chat=ANA) == ""  # ignored without an answer
    assert "blocked" in await run(commands, "/users")

    assert "block yourself" in await run(commands, "/block 1")
    assert "Unblocked" in await run(commands, f"/unblock {ana.id}")
    assert "No products yet" in await run(commands, "/list", chat=ANA)


async def test_users_share_a_product_but_not_its_settings(
    commands, ana, source, session_factory
) -> None:
    await run(commands, f"/add {URL} 15000")
    fetches = len(source.calls)

    reply = await run(commands, f"/add {URL}", chat=ANA)
    assert "Tracking <b>#1</b>" in reply and "18,000.00 MXN" in reply
    assert len(source.calls) == fetches  # the latest price is reused, not downloaded again

    await run(commands, "/target 1 100", chat=ANA)
    await run(commands, "/pause 1", chat=ANA)
    with session_factory() as session:
        repository = ProductRepository(session)
        mine = repository.get_subscription(1, 1)
        hers = repository.get_subscription(ana.id, 1)
        assert (mine.target_price, mine.is_active) == (Decimal("15000.00"), True)
        assert (hers.target_price, hers.is_active) == (Decimal("100.00"), False)

    assert "Stopped tracking" in await run(commands, "/remove 1 yes", chat=ANA)
    with session_factory() as session:
        assert ProductRepository(session).find(1) is not None  # the owner still tracks it


async def test_nobody_sees_or_changes_someone_elses_product(commands, ana) -> None:
    await run(commands, f"/add {URL}")

    for text in ("/history 1", "/target 1 5", "/pause 1", "/remove 1 yes", "/check 1"):
        assert "No product with id 1" in await run(commands, text, chat=ANA), text
    assert "No products yet" in await run(commands, "/list", chat=ANA)


async def test_regular_users_have_a_product_limit(commands, ana, source) -> None:
    commands._policy = BotPolicy(max_products_per_user=1)
    source.pages[f"{URL}?b"] = product_page("99")
    await run(commands, f"/add {URL}", chat=ANA)

    assert "at most 1 products" in await run(commands, f"/add {URL}?b", chat=ANA)
    assert "Tracking" in await run(commands, f"/add {URL}?b")  # admins are not limited


async def test_the_add_limit_follows_its_setting(
    commands, session_factory, source, ana, clock
) -> None:
    checker = PriceChecker(session_factory, source, FakeNotifier(), rules=InsightRules())
    policy = BotPolicy(adds_per_minute=1)
    limited = BotCommands(session_factory, source, checker, InsightRules(), policy, clock=clock)
    source.pages[f"{URL}?b"] = product_page("99")
    await run(limited, f"/add {URL}", chat=ANA)

    assert "too fast" in await run(limited, f"/add {URL}?b", chat=ANA)
    assert "Tracking" in await run(limited, f"/add {URL}?b")  # admins are not limited


async def test_a_full_check_has_a_cooldown_for_regular_users(commands, ana, clock) -> None:
    await run(commands, f"/add {URL}", chat=ANA)

    assert "Checked 1" in await run(commands, "/check", chat=ANA)
    assert "try again in 10 min" in await run(commands, "/check", chat=ANA)
    assert "Laptop" in await run(commands, "/check 1", chat=ANA)  # one product is fine
    clock.now += 601
    assert "Checked 1" in await run(commands, "/check", chat=ANA)


async def test_slash_login_sends_a_one_time_dashboard_link(commands, ana, session_factory) -> None:
    reply = await run(commands, "/login", chat=ANA)

    assert 'href="https://dash.example/?login=' in reply
    token = reply.split("login=")[1].split('"')[0]
    session_token, account = accounts.start_session(
        session_factory, token, lifetime=accounts.SIGN_IN_LINK_LIFETIME
    )
    assert account.name == "Ana"
    assert accounts.start_session(session_factory, token, lifetime=accounts.INVITE_LIFETIME) is None

    assert "1 session ended" in await run(commands, "/logout", chat=ANA)
    assert accounts.account_for_session(session_factory, session_token) is None


# Sign-up approval and connecting accounts made on the dashboard


@pytest.fixture
def outbox(commands) -> list[tuple[str, str]]:
    """Messages the bot sends to other chats: (chat_id, text)."""
    sent: list[tuple[str, str]] = []

    async def send_to(chat_id: str, text: str) -> None:
        sent.append((chat_id, text))

    commands.send_to = send_to
    return sent


async def test_a_sign_up_request_waits_for_an_admin(commands, outbox, session_factory) -> None:
    commands._policy = BotPolicy(registration="approval")

    assert "admin has to approve" in await run(commands, "/start", chat="300")
    [(admin_chat, request)] = outbox
    assert admin_chat == CHAT_ID and "Sign-up request" in request and "/approve 2" in request
    assert "is waiting for an admin" in await run(commands, "/list", chat="300")
    listing = await run(commands, "/users")
    assert "#2 User 300" in listing and "waiting for approval" in listing
    assert "/approve ID" in listing

    assert "Approved #2" in await run(commands, "/approve 2")
    assert outbox[-1][0] == "300" and "approved" in outbox[-1][1]
    assert "No products yet" in await run(commands, "/list", chat="300")
    assert "not waiting for approval" in await run(commands, "/approve 2")


async def test_a_turned_down_request_is_ignored_afterwards(commands, outbox) -> None:
    commands._policy = BotPolicy(registration="approval")
    await run(commands, "/start", chat="300")

    assert "Turned down #2" in await run(commands, "/reject 2")
    assert outbox[-1] == ("300", "Sorry, your request for an account was turned down.")
    assert await run(commands, "/start", chat="300") == ""
    assert "blocked" in await run(commands, "/users")


async def test_only_admins_approve(commands, ana) -> None:
    assert "Unknown command /approve" in await run(commands, "/approve 1", chat=ANA)
    assert "Unknown command /reject" in await run(commands, "/reject 1", chat=ANA)
    assert "/approve" in await run(commands, "/help")


def _dashboard_user(session_factory, registration="approval") -> tuple[accounts.Account, str]:
    """Someone who signed in to the dashboard with Google, and the link code it shows."""
    lu = accounts.sign_in_with_identity(
        session_factory,
        provider="google",
        subject="sub-lu",
        email="lu@example.com",
        name="Lu",
        registration=registration,
    )
    return lu, accounts.create_link_code(session_factory, lu)


async def test_the_dashboard_link_connects_a_new_chat(commands, outbox, session_factory) -> None:
    lu, code = _dashboard_user(session_factory)

    # Someone may have sent the link: the chat says yes before it gets the account.
    asked = await run(commands, f"/start {code}", chat="300")
    assert "connects this chat to the dashboard account lu@example.com" in asked
    assert f"/start {code} yes" in asked
    assert accounts.account_for_chat(session_factory, "300") is None

    reply = await run(commands, f"/start {code} yes", chat="300")

    assert "Telegram is connected to your account (lu@example.com)" in reply
    assert "admin has to approve" in reply
    assert outbox == []  # the dashboard asked the admins when the account was made
    assert accounts.account_for_chat(session_factory, "300").id == lu.id
    # Already used: the same link does nothing more.
    assert "already used" in await run(commands, f"/start {code} yes", chat="301")


async def test_a_new_chat_is_warned_when_the_accounts_email_is_not_confirmed(
    commands, session_factory
) -> None:
    mallory = accounts.sign_in_with_identity(
        session_factory,
        provider="facebook",
        subject="fb-1",
        email="lu@example.com",  # anyone can type someone else's email on Facebook
        name="Lu",
        registration="open",
    )
    code = accounts.create_link_code(session_factory, mallory)

    asked = await run(commands, f"/start {code}", chat="300")

    assert "the Facebook account “Lu”" in asked and "lu@example.com" not in asked
    assert "email was not confirmed" in asked
    assert accounts.account_for_chat(session_factory, "300") is None


async def test_the_dashboard_link_needs_no_approval_when_registration_is_open(
    commands, outbox, session_factory
) -> None:
    _, code = _dashboard_user(session_factory, registration="open")

    reply = await run(commands, f"/start {code} yes", chat="300")

    assert "Go back to the dashboard" in reply and "/help" in reply
    assert outbox == []


async def test_the_dashboard_link_from_an_existing_chat_adds_google(
    commands, outbox, session_factory
) -> None:
    lu, code = _dashboard_user(session_factory)

    asked = await run(commands, f"/start {code}")  # from the owner's own chat
    assert "lets lu@example.com sign in to your account" in asked
    assert f"/start {code} yes" in asked
    assert accounts.find_account(session_factory, lu.id) is not None  # nothing joined yet

    reply = await run(commands, f"/start {code} yes")

    assert "lu@example.com now signs in to your account" in reply
    assert outbox == []  # nobody to approve: it is the owner's account
    owner = accounts.account_for_chat(session_factory, CHAT_ID)
    assert owner.email == "lu@example.com" and owner.is_admin
    assert accounts.find_account(session_factory, lu.id) is None


async def test_bad_dashboard_links(commands, session_factory) -> None:
    _, code = _dashboard_user(session_factory)

    assert "start me in a private chat" in await run(
        commands, f"/start {code}", chat="-500", kind="group"
    )
    assert "expired or was already used" in await run(commands, "/start link-made-up", chat="300")
    # An invite-looking code is still an invite, not a link.
    assert "invite link is not valid" in await run(commands, "/start made-up", chat="301")


async def test_admins_hear_about_requests_through_telegram(bot, telegram, commands) -> None:
    commands._policy = BotPolicy(registration="approval")
    telegram.message("/start", chat_id="666")

    await bot.poll_once(wait_seconds=0)

    chats = [message["chat_id"] for message in telegram.sent]
    assert chats == ["666", CHAT_ID]
    assert "/approve" in telegram.sent[1]["text"]


@pytest.fixture
def spanish(session_factory, source, clock) -> BotCommands:
    accounts.ensure_owner(session_factory, CHAT_ID)
    checker = PriceChecker(
        session_factory, source, FakeNotifier(), rules=InsightRules(), language="es"
    )
    policy = BotPolicy(dashboard_url="https://dash.example", language="es")
    return BotCommands(session_factory, source, checker, InsightRules(), policy, clock=clock)


async def test_the_bot_answers_in_spanish(spanish) -> None:
    help_text = await run(spanish, "/help")
    assert "/list - Tus productos y sus precios" in help_text
    assert "/add - Seguir un producto: /add URL [objetivo]" in help_text

    added = await run(spanish, f"/add {URL} 20000")
    assert "✅ Siguiendo <b>#1</b> Laptop" in added
    assert "Precio actual: <b>18,000.00 MXN</b>" in added

    assert "Objetivo quitado para #1 Laptop." in await run(spanish, "/target 1 quitar")
    assert "Para confirmar, envía /remove 1 si" in await run(spanish, "/remove 1")
    assert "🗑 Dejaste de seguir #1 Laptop." in await run(spanish, "/remove 1 sí")


async def test_errors_are_answered_in_spanish(spanish) -> None:
    assert "❌ Envíalo como /pause ID, con el ID de /list" in await run(spanish, "/pause")
    assert "No conozco el comando /nope. Envía /help." in await run(spanish, "/nope")


async def test_commands_from_a_group_chat_are_refused(commands, session_factory) -> None:
    # Every member of a group writes from the group's chat id: none may act as its account.
    accounts.ensure_owner(session_factory, "-700")

    reply = await run(commands, "/invite", chat="-700", kind="group")

    assert "private chat" in reply and "t.me" not in reply
