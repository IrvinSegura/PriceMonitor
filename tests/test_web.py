"""The web dashboard, through FastAPI's test client. A fake stands in for Google and Facebook,
and the Telegram bot's side of connecting a chat is done by calling the accounts service."""

from __future__ import annotations

import base64
import contextlib
import html
import re
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from fakes import FakePageSource, product_page, track
from price_monitor.config import Settings
from price_monitor.locale_es import ES
from price_monitor.scraping.errors import FetchError
from price_monitor.services import accounts
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.users import UserRepository
from price_monitor.web.app import _SharedFetcher, create_app
from price_monitor.web.auth import Identity, SignInError
from price_monitor.web.exports.photos import PhotoSource
from price_monitor.web.support import SESSION_COOKIE, STATE_COOKIE

URL = "https://store.example/p/1"
OWNER_CHAT = "100"
PHOTO = "https://store.example/img/laptop.jpg"


class FakeSignIn:
    """Google and Facebook: `start` comes straight back to the callback, and `finish` says
    the person is `identity` (or raises it, when it is an error)."""

    def __init__(self) -> None:
        self.providers = ["google", "facebook"]
        self.identity: Identity | Exception = google("ana")

    async def start(self, request: Request, provider: str, redirect_uri: str) -> Response:
        return RedirectResponse(f"{redirect_uri}?code=fake&state=fake", status_code=302)

    async def finish(self, request: Request, provider: str) -> Identity:
        if isinstance(self.identity, Exception):
            raise self.identity
        return self.identity


class FakeTelegram:
    """Messages the dashboard sends through the bot, kept instead of sent. Set `fail` to make
    Telegram refuse them."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.images: list[str | None] = []
        self.fail = False

    async def __call__(self, chat_id: str, text: str, *, image: str | None = None) -> None:
        if self.fail:
            raise RuntimeError("Telegram is down")
        self.sent.append((chat_id, text))
        self.images.append(image)


def google(subject: str, *, email: str | None = None) -> Identity:
    return Identity("google", subject, email or f"{subject}@example.com", subject.title())


class Dashboard:
    def __init__(self, client: TestClient, sign_in: FakeSignIn, sessions, settings) -> None:
        self.client = client
        self.sign_in = sign_in
        self.sessions = sessions
        self.settings = settings
        self.telegram = FakeTelegram()

    def get(self, path: str, **kwargs):
        return self.client.get(path, **kwargs)

    def post(self, path: str, data: dict | None = None, *, csrf: bool = True, **kwargs):
        form = dict(data or {})
        if csrf:
            form["csrf"] = self.csrf()
        return self.client.post(path, data=form, **kwargs)

    def csrf(self) -> str:
        pattern = r'name="csrf" value="([^"]+)"'
        # Without the bot there is no sign-out form on "/", but the add page has a form.
        found = re.search(pattern, self.get("/").text) or re.search(pattern, self.get("/add").text)
        assert found, "no form on the page"
        return found.group(1)

    def sign_in_with(self, identity: Identity, *, link: bool = False):
        self.sign_in.identity = identity
        return self.get(f"/login/{identity.provider}" + ("?link=true" if link else ""))

    def sign_in_as_owner(self):
        owner = accounts.ensure_owner(self.sessions, OWNER_CHAT)
        link = accounts.create_sign_in_link(self.sessions, owner, "http://testserver")
        return self.open_sign_in_link(link.removeprefix("http://testserver"))

    def open_sign_in_link(self, path: str):
        """Opens a one-time sign-in link and presses its Continue button."""
        page = self.get(path).text
        token = re.search(r'name="token" value="([^"]+)"', page)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page)
        assert token and csrf, "no Continue button on the page"
        return self.client.post(
            "/login-link", data={"token": html.unescape(token.group(1)), "csrf": csrf.group(1)}
        )

    def account(self) -> accounts.Account | None:
        token = self.client.cookies.get(SESSION_COOKIE)
        return accounts.account_for_session(self.sessions, token) if token else None

    def stage(self) -> str:
        stage: str = self.get("/sign-in-status").json()["stage"]
        return stage

    def link_code(self) -> str:
        found = re.search(r"start=(link-[\w-]+)", self.get("/telegram").text)
        assert found, "no Connect Telegram link on the page"
        return found.group(1)

    def connect_telegram(self, chat_id: str) -> accounts.ConnectedChat:
        """What the bot does when the chat sends /start with the page's link code."""
        return accounts.connect_chat(
            self.sessions, self.link_code(), chat_id=chat_id, confirmed=True
        )


@pytest.fixture
def source() -> FakePageSource:
    return FakePageSource({URL: product_page("1,299.00", name="Laptop", image=PHOTO)})


@pytest.fixture
def make_dashboard(session_factory, source):
    @contextlib.asynccontextmanager
    async def page_source():
        yield source

    def make(**overrides) -> Dashboard:
        values = {
            "telegram_bot_token": "123:test",
            "telegram_chat_id": OWNER_CHAT,
            "telegram_bot_username": "pm_bot",
            "dashboard_url": "http://testserver",
            "registration": "open",
            "auth_cookie_secret": "test-cookie-secret",
            # Telegram messages in their English source text; Spanish is tested on its own.
            "bot_language": "en",
            **overrides,
        }
        settings = Settings(**values)
        sign_in = FakeSignIn()
        telegram = FakeTelegram()
        photos = FakePhotos()
        app = create_app(
            settings,
            sessions=session_factory,
            sign_in=sign_in,
            page_source=page_source,
            send_telegram=telegram,
            fetch_photos=photos,
        )
        # The tests read the English pages; a browser that names no language gets Spanish.
        client = TestClient(app, headers={"Accept-Language": "en"})
        web = Dashboard(client, sign_in, session_factory, settings)
        web.telegram = telegram
        web.photos = photos
        return web

    return make


@pytest.fixture
def web(make_dashboard) -> Dashboard:
    return make_dashboard()


@pytest.fixture
def owner_web(web) -> Dashboard:
    web.sign_in_as_owner()
    return web


class FakePhotos:
    """Hands the reports a small picture for every photo URL, without the internet."""

    def __init__(self) -> None:
        self.asked: list[dict[int, PhotoSource]] = []
        self.missing: set[str] = set()

    async def __call__(self, sources: Mapping[int, PhotoSource]) -> dict[int, bytes]:
        self.asked.append(dict(sources))
        missing = self.missing
        return {key: _picture() for key, source in sources.items() if source.url not in missing}


def _picture() -> bytes:
    out = BytesIO()
    Image.new("RGB", (40, 30), "tomato").save(out, "JPEG")
    return out.getvalue()


# Pages anyone sees


def test_health_and_security_headers(web) -> None:
    response = web.get("/health")
    assert response.status_code == 200 and response.text == "ok"
    assert web.client.head("/health").status_code == 200  # uptime monitors often use HEAD

    page = web.get("/")
    assert page.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["Referrer-Policy"] == "same-origin"
    assert page.headers["Cache-Control"] == "no-store"


def test_the_sign_in_page_offers_each_provider(web) -> None:
    page = web.get("/")

    assert "Sign in with Google" in page.text and "Sign in with Facebook" in page.text
    assert "/login" in page.text  # the bot's sign-in link, for people who already use it
    assert web.stage() == "sign-in"
    assert web.get("/login/twitter").status_code == 404
    assert web.get("/products/1").text.count("Sign in with") == 2


def test_unknown_pages_are_pages(web) -> None:
    response = web.get("/nowhere")

    assert response.status_code == 404
    assert "There is nothing at this address." in response.text


# Signing up with Google or Facebook


def test_someone_new_signs_up_and_connects_telegram_later(web) -> None:
    home = web.sign_in_with(google("ana"))

    # Straight into the dashboard: Telegram is connected whenever they like.
    assert web.stage() == "ready"
    assert "No products yet" in home.text
    assert (
        'href="/telegram"' in home.text and "Connect Telegram to get your price alerts" in home.text
    )
    assert web.get("/sign-in-status").json()["telegram"] is False

    page = web.get("/telegram")
    assert "Not connected" in page.text and "data-watch-telegram" in page.text
    assert "https://t.me/pm_bot?start=link-" in page.text
    assert "<svg" in page.text  # the QR code, for a phone
    # Where t.me can't open the app (no Telegram installed), the message to send by hand.
    assert "/start link-" in page.text
    assert (
        "https://web.telegram.org/k/#?tgaddr=tg%3A%2F%2Fresolve%3Fdomain%3Dpm_bot%26start%3Dlink-"
        in page.text
    )
    account = web.account()
    assert account is not None and account.email == "ana@example.com"
    assert account.chat_id is None and not account.is_pending

    code = web.link_code()
    assert web.link_code() == code  # the same code on every reload
    # The state cookie is signed, not encrypted: it holds a nonce, never the code.
    state = web.client.cookies.get(STATE_COOKIE) or ""
    payload = base64.b64decode(state.split(".", 1)[0] + "==").decode()
    assert "link_code" in payload and code.removeprefix("link-") not in payload

    connected = web.connect_telegram("200")
    assert not connected.merged and connected.account.chat_id == "200"
    assert web.get("/sign-in-status").json() == {"stage": "ready", "telegram": True}
    page = web.get("/telegram")
    assert "Connected" in page.text and "data-watch-telegram" not in page.text
    assert "Send a test message" in page.text
    home = web.get("/")
    assert "No products yet" in home.text and "ana@example.com" in home.text
    assert "Connect Telegram to get your price alerts" not in home.text
    assert "Add Google sign-in" not in home.text  # it already has one
    assert 'href="/admin/users"' not in home.text


def test_facebook_works_the_same_way(web) -> None:
    web.sign_in_with(Identity("facebook", "fb-1", None, "Bea"))

    account = web.account()
    assert account is not None and account.provider == "facebook" and account.name == "Bea"
    assert web.stage() == "ready"


def test_signing_in_again_finds_the_same_account(web, make_dashboard) -> None:
    web.sign_in_with(google("ana"))
    first = web.account()

    again = make_dashboard()
    again.sign_in_with(google("ana", email="ana@new.example"))

    second = again.account()
    assert first is not None and second is not None
    assert second.id == first.id and second.email == "ana@new.example"


def test_under_approval_a_new_account_waits_for_an_admin(make_dashboard) -> None:
    web = make_dashboard(registration="approval")
    accounts.ensure_owner(web.sessions, OWNER_CHAT)  # the admin to ask
    assert "An admin approves new accounts" in web.get("/").text

    web.sign_in_with(google("ana"))
    assert web.stage() == "waiting"
    waiting = web.get("/")
    assert "Almost there" in waiting.text and 'href="/telegram"' in waiting.text
    # The admins hear about it in Telegram, without waiting for Ana to connect hers.
    [(admin_chat, request)] = web.telegram.sent
    assert admin_chat == OWNER_CHAT and "Sign-up request" in request and "/approve" in request

    web.connect_telegram("200")  # also possible while waiting
    assert web.stage() == "waiting"
    assert 'href="/telegram"' not in web.get("/").text
    account = web.account()
    assert account is not None
    accounts.approve(web.sessions, account.id)
    assert web.stage() == "ready"


def test_a_rejected_account_cannot_sign_in(make_dashboard) -> None:
    web = make_dashboard(registration="approval")
    web.sign_in_with(google("ana"))
    web.connect_telegram("200")
    account = web.account()
    assert account is not None
    accounts.reject(web.sessions, account.id)

    assert web.stage() == "sign-in"  # rejecting ends its sessions at once

    fresh = make_dashboard(registration="approval")
    page = fresh.sign_in_with(google("ana"))
    assert page.status_code == 403 and "Account blocked" in page.text
    assert SESSION_COOKIE not in fresh.client.cookies


def test_a_bot_user_who_signs_up_keeps_their_account_and_session(web) -> None:
    bot_user = accounts.register(
        web.sessions, chat_id="200", name="Ana", invite_code=None, registration="open"
    )
    with web.sessions.begin() as session:
        user = UserRepository(session).get(bot_user.id)
        track(session, url=URL, name="Laptop", user=user)

    web.sign_in_with(google("ana"))
    connected = web.connect_telegram("200")

    assert connected.merged and connected.account.id == bot_user.id
    account = web.account()  # the same browser, now signed in to the joined account
    assert account is not None and account.id == bot_user.id
    assert account.provider == "google"
    assert "Laptop" in web.get("/").text


def test_products_added_before_connecting_join_the_bot_account(web) -> None:
    bot_user = accounts.register(
        web.sessions, chat_id="200", name="Ana", invite_code=None, registration="open"
    )
    web.sign_in_with(google("ana"))
    web.post("/products", {"url": URL})  # tracked on the dashboard before connecting

    connected = web.connect_telegram("200")

    assert connected.merged and connected.account.id == bot_user.id
    with web.sessions() as session:
        [subscription] = ProductRepository(session).subscriptions_of(bot_user.id)
    assert subscription.product.name == "Laptop"
    assert "Laptop" in web.get("/").text


def test_the_telegram_page_sends_a_test_message(web) -> None:
    web.sign_in_with(google("ana"))
    assert web.post("/telegram/test", follow_redirects=False).headers["location"] == "/telegram"
    assert web.telegram.sent == []  # nothing to send to yet

    web.connect_telegram("200")
    page = web.post("/telegram/test")

    assert "Test message sent" in page.text
    assert (
        web.telegram.sent[-1][0] == "200" and "Test from Price Monitor" in web.telegram.sent[-1][1]
    )
    web.telegram.fail = True
    assert "Telegram did not take the message" in web.post("/telegram/test").text


def test_the_telegram_page_says_when_the_bot_is_not_answering(web) -> None:
    web.sign_in_with(google("ana"))

    # The monitor, which runs the bot, never ran in this test.
    assert "The bot is not answering right now" in web.get("/telegram").text


def test_the_telegram_page_needs_the_bot(make_dashboard) -> None:
    web = make_dashboard(telegram_bot_token=None, telegram_chat_id=None)

    assert web.get("/telegram").status_code == 404
    assert 'href="/telegram"' not in web.get("/").text


def test_the_bookmark_link_survives_signing_in(web) -> None:
    # Clicked on a store's page while signed out: the sign-in page, then the filled-in form.
    target = "/add?url=" + URL
    assert "Sign in with Google" in web.get(target).text

    page = web.sign_in_with(google("ana"))

    assert page.url.path == "/add" and f'value="{URL}"' in page.text
    assert web.get("/").url.path == "/"  # used once


def test_signing_in_without_a_page_asked_for_goes_home(web) -> None:
    web.get("/")
    assert web.sign_in_with(google("ana")).url.path == "/"


def test_problems_with_the_provider_are_shown(web) -> None:
    web.sign_in.identity = SignInError("The sign-in was cancelled.")

    page = web.get("/login/google")

    assert "The sign-in was cancelled." in page.text
    assert web.account() is None
    # A callback without a sign-in started from here goes back to the start.
    assert web.get("/oauth2callback", follow_redirects=False).headers["location"] == "/"


# The bot's sign-in links


def test_a_sign_in_link_from_the_bot_works_once(web, make_dashboard) -> None:
    owner = accounts.ensure_owner(web.sessions, OWNER_CHAT)
    link = accounts.create_sign_in_link(web.sessions, owner, "http://testserver")
    path = link.removeprefix("http://testserver")

    # Opening the link (a preview, a mail scanner) signs nobody in: only its button does.
    web.get(path)
    assert web.account() is None
    home = web.open_sign_in_link(path)
    assert "No products yet" in home.text and 'href="/admin/users"' in home.text
    assert web.stage() == "ready"

    other = make_dashboard()
    assert "already used or has expired" in other.open_sign_in_link(path).text
    assert other.account() is None


def test_a_sign_in_link_needs_the_pages_form_token(web) -> None:
    owner = accounts.ensure_owner(web.sessions, OWNER_CHAT)
    link = accounts.create_sign_in_link(web.sessions, owner, "http://testserver")
    token = link.split("login=")[1]

    # A page elsewhere can't post the link for a visitor and sign them in as someone else.
    refused = web.client.post("/login-link", data={"token": token, "csrf": "forged"})

    assert refused.status_code == 403 and web.account() is None


def test_a_session_in_the_address_is_ignored(web) -> None:
    # Accepting one would let anyone sign a victim in to the sender's account (fixation).
    owner = accounts.ensure_owner(web.sessions, OWNER_CHAT)
    token = accounts.open_session(web.sessions, owner, lifetime=timedelta(days=1))

    web.get(f"/?session={token}")
    assert web.client.cookies.get(SESSION_COOKIE) is None
    assert web.account() is None


def test_signing_out_needs_the_form_token_and_ends_the_session(owner_web) -> None:
    token = owner_web.client.cookies.get(SESSION_COOKIE)

    refused = owner_web.post("/logout", csrf=False)
    assert refused.status_code == 403 and "This form expired" in refused.text
    assert owner_web.account() is not None

    owner_web.post("/logout")
    assert owner_web.stage() == "sign-in"
    assert accounts.account_for_session(owner_web.sessions, token) is None


def test_a_bot_user_can_add_google_sign_in(owner_web, make_dashboard) -> None:
    home = owner_web.get("/")
    assert "/login/google?link=true" in home.text and "Add Facebook sign-in" in home.text

    page = owner_web.sign_in_with(google("owner"), link=True)
    assert "You can now sign in with Google." in page.text
    assert "Add Google sign-in" not in page.text

    fresh = make_dashboard()
    fresh.sign_in_with(google("owner"))
    account = fresh.account()
    assert account is not None and account.is_admin and account.chat_id == OWNER_CHAT


def test_a_sign_in_used_by_another_account_is_not_added(owner_web, make_dashboard) -> None:
    make_dashboard().sign_in_with(google("ana"))

    page = owner_web.sign_in_with(google("ana"), link=True)

    assert "already signs in to another Price Monitor account" in page.text
    account = owner_web.account()
    assert account is not None and account.provider is None and account.is_admin


# Products


def test_adding_a_product(owner_web) -> None:
    page = owner_web.post("/products", {"url": URL, "target": "1000"})

    assert page.url.path == "/products/1"
    assert "Tracking Laptop. Current price: 1,299.00 MXN." in page.text
    assert "Laptop" in owner_web.get("/").text

    duplicate = owner_web.post("/products", {"url": URL})
    assert duplicate.status_code == 400 and "already" in duplicate.text
    assert f'value="{URL}"' in duplicate.text  # the form keeps what was typed

    bad = owner_web.post("/products", {"url": "not a url"})
    assert bad.status_code == 400 and 'role="alert"' in bad.text


def test_only_admins_choose_to_read_a_product_with_the_browser(web) -> None:
    web.sign_in_with(google("ana"))
    assert 'name="force_browser"' not in web.get("/add").text

    web.post("/products", {"url": URL, "force_browser": "true"})

    with web.sessions() as session:
        [product] = ProductRepository(session).list_products()
    assert not product.needs_browser


def test_a_page_that_cannot_be_read_is_explained(owner_web, source) -> None:
    other = "https://store.example/p/2"
    source.pages[other] = FetchError("HTTP 503")

    page = owner_web.post("/products", {"url": other, "name": "Phone"})
    assert page.status_code == 400
    assert "HTTP 503" in page.text and "Save without reading the page first" in page.text

    saved = owner_web.post("/products", {"url": other, "name": "Phone", "skip_check": "true"})
    assert "Tracking Phone." in saved.text


def test_the_product_page_shows_history_by_period(owner_web) -> None:
    owner_web.post("/products", {"url": URL, "skip_check": "true", "name": "Laptop"})
    now = utcnow()
    with owner_web.sessions.begin() as session:
        repository = ProductRepository(session)
        product = repository.get(1)
        for days_ago, price in ((200, "1500"), (60, "1400"), (10, "1300"), (1, "1200")):
            repository.record_observation(
                product,
                price=Decimal(price),
                currency="MXN",
                source="test",
                observed_at=now - timedelta(days=days_ago),
            )

    month = owner_web.get("/products/1?period=30")
    assert '<svg class="chart"' in month.text
    assert "1,200.00" in month.text and "1,500.00" not in month.text
    assert 'href="?period=30" aria-current="page"' in month.text

    everything = owner_web.get("/products/1?period=all")
    assert "1,500.00" in everything.text

    unknown = owner_web.get("/products/1?period=bogus")
    assert 'href="?period=90" aria-current="page"' in unknown.text

    jump = owner_web.get("/products?id=1&period=30", follow_redirects=False)
    assert jump.headers["location"] == "/products/1?period=30"


def test_managing_a_product(owner_web) -> None:
    owner_web.post("/products", {"url": URL})

    assert (
        "Target for Laptop set to 900.00 MXN."
        in owner_web.post("/products/1/target", {"target": "900"}).text
    )
    assert "greater than zero" in owner_web.post("/products/1/target", {"target": "0"}).text
    assert "Target cleared for Laptop." in owner_web.post("/products/1/target").text

    assert "Laptop paused." in owner_web.post("/products/1/active", {"active": "false"}).text
    assert "Laptop resumed." in owner_web.post("/products/1/active", {"active": "true"}).text

    browser = owner_web.post("/products/1/browser", {"browser": "true"})
    assert "Laptop will be read with a browser." in browser.text

    assert "Tick the box to confirm." in owner_web.post("/products/1/remove").text
    removed = owner_web.post("/products/1/remove", {"confirm": "true"})
    assert "Stopped tracking Laptop." in removed.text
    assert owner_web.get("/products/1").status_code == 404
    assert (
        "That product no longer exists."
        in owner_web.post("/products/1/active", {"active": "true"}).text
    )


def test_every_change_to_a_product_is_told_in_telegram(owner_web) -> None:
    owner_web.post("/products", {"url": URL, "target": "1000"})
    owner_web.post("/products/1/target", {"target": "1400"})
    owner_web.post("/products/1/target", {"target": "0"})  # refused: nothing is told
    owner_web.post("/products/1/target")
    owner_web.post("/products/1/active", {"active": "false"})
    owner_web.post("/products/1/active", {"active": "true"})
    owner_web.post("/products/1/browser", {"browser": "true"})
    owner_web.post("/products/1/remove")  # not confirmed: nothing is told
    owner_web.post("/products/1/remove", {"confirm": "true"})

    sent = owner_web.telegram.sent
    assert {chat for chat, _ in sent} == {OWNER_CHAT}
    texts = [text for _, text in sent]
    assert [text.splitlines()[0] for text in texts] == [
        "🆕 Now tracking <b>Laptop</b>",
        "🎯 New target for <b>Laptop</b>",
        "🎯 Target cleared for <b>Laptop</b>",
        "⏸ Paused <b>Laptop</b>",
        "▶️ Resumed <b>Laptop</b>",
        "⚙️ Changed how we read <b>Laptop</b>",
        "🗑 Stopped tracking <b>Laptop</b>",
    ]
    assert "Current price: <b>1,299.00 MXN</b>" in texts[0] and "Target: 1,000.00" in texts[0]
    assert "already at or below your target" in texts[1]
    assert all(f'<a href="{URL}">Open product</a>' in text for text in texts)
    assert owner_web.telegram.images == [PHOTO] * len(texts)


def test_a_telegram_failure_does_not_undo_the_change(owner_web) -> None:
    owner_web.telegram.fail = True

    page = owner_web.post("/products", {"url": URL})

    assert page.url.path == "/products/1" and "Tracking Laptop." in page.text
    assert owner_web.telegram.sent == []


def test_product_names_from_the_page_are_escaped_in_telegram(owner_web) -> None:
    owner_web.post("/products", {"url": URL, "name": "<b>Cheap</b> & good"})

    first_line = owner_web.telegram.sent[0][1].splitlines()[0]
    assert first_line == "🆕 Now tracking <b>&lt;b&gt;Cheap&lt;/b&gt; &amp; good</b>"


def test_telegram_messages_follow_the_bots_language_not_the_visitors(make_dashboard) -> None:
    web = make_dashboard(bot_language="es")
    web.sign_in_as_owner()
    web.client.cookies.set("pm_lang", "en")  # the page itself stays in English

    page = web.post("/products", {"url": URL, "target": "1000"})

    assert "Tracking Laptop." in page.text
    [(_chat, text)] = web.telegram.sent
    assert text.splitlines()[0] == "🆕 Ahora sigues <b>Laptop</b>"
    assert "Precio actual: <b>1,299.00 MXN</b>" in text and "Ver producto" in text


def test_approval_is_told_in_the_bots_language(make_dashboard) -> None:
    admin = make_dashboard(bot_language="es")
    admin.sign_in_as_owner()
    with admin.sessions.begin() as session:
        ana = UserRepository(session).add(name="Ana", chat_id="200", is_pending=True)

    admin.post(f"/admin/users/{ana.id}/approve")

    assert admin.telegram.sent == [("200", ES[accounts.APPROVED_MESSAGE])]


def test_without_telegram_nothing_is_sent(make_dashboard) -> None:
    web = make_dashboard(telegram_bot_token=None)
    web.post("/products", {"url": URL})
    web.post("/products/1/active", {"active": "false"})

    assert web.telegram.sent == []


def test_people_only_see_and_change_their_own_products(owner_web, make_dashboard) -> None:
    owner_web.post("/products", {"url": URL})
    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")

    assert ana.get("/products/1").status_code == 404
    assert "Laptop" not in ana.get("/").text
    assert (
        "That product no longer exists." in ana.post("/products/1/active", {"active": "false"}).text
    )

    ana.post("/products", {"url": URL})  # the same page: shared, not read again
    refused = ana.post("/products/1/browser", {"browser": "true"})
    assert refused.status_code == 403 and "Only admins" in refused.text


def test_forms_need_a_ready_account(make_dashboard) -> None:
    web = make_dashboard(registration="approval")
    web.sign_in_with(google("ana"))  # waiting for an admin

    response = web.post("/products", {"url": URL}, follow_redirects=False)

    assert response.status_code == 303 and response.headers["location"] == "/"


def test_a_read_only_dashboard_has_no_forms(make_dashboard) -> None:
    web = make_dashboard(dashboard_read_only=True)
    web.sign_in_as_owner()

    assert 'href="/add"' not in web.get("/").text
    refused = web.post("/products", {"url": URL})
    assert refused.status_code == 403 and "read-only" in refused.text


def test_without_telegram_the_dashboard_is_the_owners(make_dashboard) -> None:
    web = make_dashboard(telegram_bot_token=None, telegram_chat_id=None)

    home = web.get("/")
    assert 'href="/add"' in home.text and "Sign out" not in home.text
    assert web.stage() == "ready"
    assert web.get("/login/google").status_code == 404
    assert "Tracking Laptop." in web.post("/products", {"url": URL}).text


# The admin panel


def test_the_admin_panel_is_for_admins_only(owner_web, make_dashboard) -> None:
    owner_web.post("/products", {"url": URL})
    panel = owner_web.get("/admin/product/list")
    assert panel.status_code == 200 and "Laptop" in panel.text

    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")
    refused = ana.get("/admin/product/list", follow_redirects=False)
    assert refused.status_code in (302, 303) and refused.headers["location"].endswith("/")

    nobody = make_dashboard().get("/admin/", follow_redirects=False)
    assert nobody.status_code in (302, 303)


def test_the_admin_panel_refuses_posts_from_other_sites(owner_web) -> None:
    owner_web.post("/products", {"url": URL})
    path = "/admin/product/delete?pks=1"

    for headers in ({"origin": "https://evil.example"}, {}):
        refused = owner_web.client.delete(path, headers=headers)
        assert refused.status_code == 403
    assert "Laptop" in owner_web.get("/admin/product/list").text

    same_site = owner_web.client.delete(path, headers={"origin": "http://testserver"})
    assert same_site.status_code != 403


def test_admins_get_a_sub_tab_for_each_admin_section(owner_web) -> None:
    owner_web.post("/products", {"url": URL})
    home = owner_web.get("/").text
    sections = re.findall(r'href="(/admin/[a-z]+)"', home)

    assert sections == [
        "/admin/users",
        "/admin/products",
        "/admin/subscriptions",
        "/admin/alerts",
        "/admin/invites",
    ]
    for path in sections:
        page = owner_web.get(path)
        # Inside the dashboard: its sidebar, with this sub-tab marked as the current page.
        assert page.status_code == 200, path
        assert f'href="{path}" aria-current="page"' in page.text, path
        # No "Advanced panel" button in the header any more.
        assert not re.search(r'href="/admin/[\w-]+/list"', page.text), path
    assert "Laptop" in owner_web.get("/admin/products").text


def test_admin_sections_are_for_admins_only(owner_web, make_dashboard) -> None:
    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")

    assert 'href="/admin/users"' not in ana.get("/").text
    assert ana.get("/admin/users").status_code == 403
    assert ana.post("/admin/invites").status_code == 403

    local = make_dashboard(telegram_bot_token=None, telegram_chat_id=None)
    assert local.get("/admin/users").status_code == 404


def test_admins_approve_and_block_people(owner_web, make_dashboard) -> None:
    ana = make_dashboard(registration="approval")
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")
    account = ana.account()
    assert account is not None and ana.stage() == "waiting"

    users = owner_web.get("/admin/users").text
    assert f'action="/admin/users/{account.id}/approve"' in users

    approved = owner_web.post(f"/admin/users/{account.id}/approve")
    assert "Ana can now use Price Monitor." in approved.text
    assert ana.stage() == "ready"

    blocked = owner_web.post(f"/admin/users/{account.id}/block", {"blocked": "true"})
    assert "Ana was blocked." in blocked.text and ana.stage() == "sign-in"

    owner = owner_web.account()
    assert owner is not None
    refused = owner_web.post(f"/admin/users/{owner.id}/block", {"blocked": "true"})
    assert "Admins cannot be blocked" in refused.text


def test_admins_create_and_revoke_invites(owner_web) -> None:
    created = owner_web.post("/admin/invites")
    found = re.search(r'data-copy="(https://t\.me/pm_bot\?start=[^"]+)"', created.text)
    assert found, "the new invite link is shown once"
    assert found.group(1) not in owner_web.get("/admin/invites").text

    revoked = owner_web.post("/admin/invites/1/revoke")
    assert "Invite revoked." in revoked.text and "No invites yet." in revoked.text


def pending_ana(make_dashboard) -> tuple[Dashboard, accounts.Account]:
    ana = make_dashboard(registration="approval")
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")
    account = ana.account()
    assert account is not None and ana.stage() == "waiting"
    return ana, account


def test_approving_tells_the_person_on_telegram(owner_web, make_dashboard) -> None:
    _ana, account = pending_ana(make_dashboard)
    assert 'class="count attention"' in owner_web.get("/").text  # a sign-up is waiting

    owner_web.post(f"/admin/users/{account.id}/approve")

    assert owner_web.telegram.sent == [("200", accounts.APPROVED_MESSAGE)]
    assert 'class="count attention"' not in owner_web.get("/").text


def test_when_telegram_fails_the_admin_is_told(owner_web, make_dashboard) -> None:
    ana, account = pending_ana(make_dashboard)
    owner_web.telegram.fail = True

    approved = owner_web.post(f"/admin/users/{account.id}/approve")

    assert "Telegram did not take the message, so tell them yourself." in approved.text
    assert ana.stage() == "ready"  # the approval itself went through


def test_rejecting_blocks_until_unblocked(owner_web, make_dashboard) -> None:
    ana, account = pending_ana(make_dashboard)

    rejected = owner_web.post(f"/admin/users/{account.id}/reject")
    assert "Ana was turned down." in rejected.text
    assert owner_web.telegram.sent == [("200", accounts.REJECTED_MESSAGE)]
    assert ana.stage() == "sign-in"

    # Settled: a second reject, or an approve, does nothing.
    again = owner_web.post(f"/admin/users/{account.id}/approve")
    assert "is not waiting for approval" in again.text

    unblocked = owner_web.post(f"/admin/users/{account.id}/block", {"blocked": "false"})
    assert "Ana was unblocked." in unblocked.text


def test_a_blocked_sign_up_cannot_be_approved(owner_web, make_dashboard) -> None:
    _ana, account = pending_ana(make_dashboard)
    owner_web.post(f"/admin/users/{account.id}/block", {"blocked": "true"})

    refused = owner_web.post(f"/admin/users/{account.id}/approve")

    assert "is not waiting for approval" in refused.text
    assert owner_web.telegram.sent == []


def test_a_used_invite_cannot_be_revoked(owner_web) -> None:
    owner_web.post("/admin/invites")
    code = re.search(r"start=([\w-]+)", owner_web.post("/admin/invites").text)
    assert code
    accounts.register(
        owner_web.sessions,
        chat_id="300",
        name="Luis",
        invite_code=code.group(1),
        registration="invite",
    )

    revoked = owner_web.post("/admin/invites/2/revoke")

    assert "That invite was already used or no longer exists." in revoked.text
    assert "Luis" in revoked.text


def test_new_invite_links_are_not_kept_in_the_cookie(owner_web) -> None:
    created = owner_web.post("/admin/invites")
    link = re.search(r'data-copy="(https://t\.me/[^"]+)"', created.text)
    assert link
    cookies = " ".join(owner_web.client.cookies.values())
    assert link.group(1).rsplit("=", 1)[1] not in cookies


def test_admin_forms_are_refused_when_read_only(make_dashboard) -> None:
    web = make_dashboard(dashboard_read_only=True)
    web.sign_in_as_owner()

    assert web.get("/admin/users").status_code == 200
    assert web.post("/admin/invites").status_code == 403
    # Nor is SQLAdmin there to change things behind the dashboard's back.
    assert web.get("/admin/user/list").status_code == 404


def test_without_telegram_there_is_no_admin_at_all(make_dashboard) -> None:
    local = make_dashboard(telegram_bot_token=None, telegram_chat_id=None)

    assert local.post("/admin/invites").status_code == 404
    assert local.get("/admin/user/list").status_code == 404


def test_the_dashboards_admin_pages_keep_the_security_policy(owner_web) -> None:
    page = owner_web.get("/admin/users")
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]


def test_the_telegram_page_shows_the_bot_name_in_bold(web) -> None:
    web.sign_in_with(google("ana"))
    web.connect_telegram("200")
    assert "<strong>@pm_bot</strong>" in web.get("/telegram").text


# Adding products and copying their links


def test_the_add_page_lists_every_product_link_to_copy(owner_web) -> None:
    empty = owner_web.get("/add")
    assert empty.status_code == 200 and 'action="/products"' in empty.text
    assert "data-copy=" not in empty.text

    owner_web.post("/products", {"url": URL})
    page = owner_web.get("/add").text

    assert f'data-copy="{URL}"' in page and f'value="{URL}"' in page
    assert 'href="/products/1"' in page


def test_the_add_page_has_a_store_window_with_the_stores_already_tracked(owner_web) -> None:
    assert 'id="store-window"' in owner_web.get("/add").text
    owner_web.post("/products", {"url": URL})

    page = owner_web.get("/add").text

    assert 'data-store-shortcut="https://store.example/"' in page
    # The window offers the bookmark that brings the product back, and the page the bookmark
    # opens can say it handed the link over.
    assert page.count("data-bookmarklet") == 2 and "data-handoff hidden" in page


def test_no_page_shows_other_sites_inside_it(owner_web) -> None:
    # Stores open in a tab of their own, so even the add page keeps every frame out.
    policy = owner_web.get("/add").headers["Content-Security-Policy"]
    assert "frame-src" not in policy and "frame-ancestors 'none'" in policy
    assert owner_web.get("/store-frame", params={"url": URL}).status_code == 404


def test_the_bookmark_fills_in_the_add_form(owner_web) -> None:
    page = owner_web.get("/add", params={"url": URL}).text

    assert f'value="{URL}"' in page
    assert "data-bookmarklet" in page and "/add?url=" in page
    assert owner_web.get("/").text.count("Laptop") == 0  # nothing is added until it's sent


def test_a_read_only_dashboard_has_no_add_page(make_dashboard) -> None:
    web = make_dashboard(dashboard_read_only=True)
    web.sign_in_as_owner()

    response = web.get("/add", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"


# Languages


def test_pages_follow_the_browsers_language(owner_web) -> None:
    english = owner_web.get("/")
    assert '<html lang="en">' in english.text and "Your products" in english.text

    spanish = owner_web.get("/", headers={"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"})
    assert '<html lang="es">' in spanish.text and "Tus productos" in spanish.text

    # A browser that names no language the dashboard has gets Spanish.
    for header in ("", "de-DE,fr;q=0.8"):
        default = owner_web.get("/", headers={"Accept-Language": header})
        assert '<html lang="es">' in default.text and "Tus productos" in default.text


def test_the_language_switch_is_remembered(owner_web) -> None:
    switched = owner_web.get("/language/es?next=/add", follow_redirects=False)
    assert switched.status_code == 303 and switched.headers["location"] == "/add"

    page = owner_web.get("/add", headers={"Accept-Language": "en"})
    assert "Agregar producto" in page.text and "Enlaces de tus productos" in page.text

    added = owner_web.post("/products", {"url": URL, "target": "1000"})
    assert "Ahora sigues Laptop. Precio actual: 1,299.00 MXN." in added.text

    bad = owner_web.post("/products", {"url": URL, "target": "0"})
    assert "El precio objetivo debe ser mayor que cero" in bad.text


@pytest.mark.parametrize("target", ["//evil.example", "https://evil.example", r"/\evil.example"])
def test_the_language_switch_only_goes_back_to_this_site(web, target) -> None:
    response = web.get("/language/es", params={"next": target}, follow_redirects=False)
    assert response.headers["location"] == "/"


def test_an_unknown_language_is_not_found(web) -> None:
    assert web.get("/language/xx").status_code == 404


def test_charts_draw_a_dot_per_price_not_per_check() -> None:
    from datetime import timedelta
    from decimal import Decimal

    from price_monitor.core.insights import PricePoint
    from price_monitor.storage.models import utcnow
    from price_monitor.web.charts import price_chart

    start = utcnow() - timedelta(days=365)
    points = [  # a year of hourly checks; the price changes every 1,000 hours
        PricePoint(start + timedelta(hours=hour), Decimal(90 if (hour // 1000) % 2 else 100))
        for hour in range(24 * 365)
    ]

    svg = str(price_chart(points, usual=None, target=None, currency="MXN"))

    assert svg.count('class="dot"') == 10  # 9 prices and the latest check
    assert len(svg) < 20_000


def test_admins_see_when_the_monitor_stopped(owner_web) -> None:
    from datetime import timedelta

    from price_monitor.storage.models import utcnow
    from price_monitor.storage.status import ROUND_FINISHED, StatusRepository

    def last_round(ago: timedelta) -> None:
        with owner_web.sessions.begin() as session:
            StatusRepository(session).set(ROUND_FINISHED, utcnow() - ago)

    last_round(timedelta(minutes=10))
    assert "The price monitor stopped" not in owner_web.get("/").text

    last_round(timedelta(hours=5))
    page = owner_web.get("/").text
    assert "The price monitor stopped: its last round of checks was at" in page
    assert 'class="notice error" role="alert"' in page


# Roles: every new account is a regular user; only the main admin changes roles


BOSS_EMAIL = "boss@example.com"


def test_new_accounts_are_regular_users(make_dashboard) -> None:
    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    account = ana.account()

    assert account is not None and not account.is_admin


def test_the_main_admin_is_an_admin_from_the_first_sign_in(make_dashboard) -> None:
    boss = make_dashboard(admin_email=BOSS_EMAIL, registration="approval")
    boss.sign_in_with(google("boss", email="Boss@Example.com"))
    account = boss.account()
    assert account is not None and account.is_admin and not account.is_pending

    # Facebook may hand over an email it never verified: it makes nobody the main admin.
    other = make_dashboard(admin_email=BOSS_EMAIL)
    other.sign_in_with(Identity("facebook", "fb-1", BOSS_EMAIL, "Not the boss"))
    impostor = other.account()
    assert impostor is not None and not impostor.is_admin


def test_only_the_main_admin_gives_and_takes_the_admin_role(owner_web, make_dashboard) -> None:
    boss = make_dashboard(admin_email=BOSS_EMAIL)
    boss.sign_in_with(google("boss", email=BOSS_EMAIL))
    boss.connect_telegram("300")
    ana = make_dashboard(admin_email=BOSS_EMAIL)
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")
    ana_id = ana.account().id

    users = boss.get("/admin/users").text
    assert "Main admin" in users
    assert f'action="/admin/users/{ana_id}/role"' in users

    made = boss.post(f"/admin/users/{ana_id}/role", {"admin": "true"})
    assert "Ana is now an admin." in made.text
    assert ana.account().is_admin

    # Ana is an admin now, but not the main one: no role buttons, and the server refuses.
    assert "/role" not in ana.get("/admin/users").text
    boss_id = boss.account().id
    assert ana.post(f"/admin/users/{boss_id}/role", {"admin": "false"}).status_code == 403

    taken = boss.post(f"/admin/users/{ana_id}/role", {"admin": "false"})
    assert "Ana is now a regular user." in taken.text
    assert not ana.account().is_admin


def test_the_main_admin_keeps_the_owner_and_themself_as_admins(make_dashboard) -> None:
    boss = make_dashboard(admin_email=BOSS_EMAIL)
    boss.sign_in_with(google("boss", email=BOSS_EMAIL))
    boss.connect_telegram("300")
    owner = accounts.ensure_owner(boss.sessions, OWNER_CHAT)

    refused = boss.post(f"/admin/users/{owner.id}/role", {"admin": "false"})
    assert "stays an admin" in refused.text
    refused = boss.post(f"/admin/users/{boss.account().id}/role", {"admin": "false"})
    assert "You can&#39;t change your own role" in refused.text


def test_the_advanced_panel_cannot_change_roles() -> None:
    from price_monitor.web.admin import UserAdmin

    # Edits go through Admin > Users, which keeps the role rules; nothing is exported to CSV.
    assert UserAdmin.can_edit is False and UserAdmin.can_export is False


# The account menu at the top right: profile, light/dark and language


def test_the_account_menu_holds_profile_theme_language_and_sign_out(owner_web) -> None:
    page = owner_web.get("/").text
    menu = page[page.index('class="profile-menu top"') :]

    assert 'href="/profile"' in menu
    assert 'role="switch"' in menu and 'href="/theme/dark?next=/"' in menu
    assert 'href="/language/es?next=/"' in menu
    assert 'action="/logout"' in menu
    # Without a saved choice the page follows the device's theme.
    assert "data-theme=" not in page[: page.index("<head>")]


def test_the_theme_switch_is_remembered(owner_web) -> None:
    switched = owner_web.get("/theme/dark?next=/add", follow_redirects=False)
    assert switched.status_code == 303 and switched.headers["location"] == "/add"

    page = owner_web.get("/add").text
    assert '<html lang="en" data-theme="dark">' in page
    assert 'href="/theme/light?next=/add"' in page and 'aria-checked="true"' in page

    assert owner_web.get("/theme/blue").status_code == 404
    away = owner_web.get("/theme/light?next=//evil.example", follow_redirects=False)
    assert away.headers["location"] == "/"


def test_people_edit_their_name_on_the_profile_page(owner_web) -> None:
    page = owner_web.get("/profile").text
    assert 'action="/profile"' in page and "Administrator" in page

    saved = owner_web.post("/profile", {"name": "  Irvin   S.  "})
    assert "Profile saved." in saved.text
    assert owner_web.account().name == "Irvin S."

    refused = owner_web.post("/profile", {"name": "   "})
    assert "Write a name" in refused.text
    assert owner_web.post("/profile", {"name": "x" * 101}).status_code == 200
    assert owner_web.account().name == "Irvin S."


def test_the_profile_needs_an_account_and_the_form_token(owner_web, make_dashboard) -> None:
    assert owner_web.post("/profile", {"name": "Nope"}, csrf=False).status_code == 403

    signed_out = make_dashboard()
    assert 'action="/profile"' not in signed_out.get("/profile").text


def test_regular_users_see_their_role_on_the_profile(make_dashboard) -> None:
    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")

    page = ana.get("/profile").text
    assert "Regular user" in page and "Connected" in page


def test_the_sidebar_has_the_account_menu_too(owner_web) -> None:
    page = owner_web.get("/").text
    sidebar = page[page.index('id="sidebar"') : page.index("</aside>")]

    assert 'class="profile-menu side"' in sidebar and 'href="/profile"' in sidebar
    # Two menus on the page, so their labels have their own ids.
    assert 'id="theme-label-side"' in page and 'id="theme-label-top"' in page


def test_the_sidebar_can_be_hidden_and_shown(owner_web) -> None:
    hidden = owner_web.get("/sidebar/hide?next=/add", follow_redirects=False)
    assert hidden.status_code == 303 and hidden.headers["location"] == "/add"
    assert 'class="app side-hidden"' in owner_web.get("/add").text

    owner_web.get("/sidebar/show?next=/add")
    assert 'class="app"' in owner_web.get("/add").text
    assert owner_web.get("/sidebar/sideways").status_code == 404


# Admin: making and editing users, and their reports


def welcome_link_in(page: str) -> str:
    found = re.search(r'data-copy="http://testserver(/\?login=[^"]+)"', page)
    assert found, "no sign-in link on the page"
    return found.group(1)


def test_admins_create_a_user_who_signs_in_with_the_link(owner_web, make_dashboard) -> None:
    form = owner_web.get("/admin/users/new")
    assert form.status_code == 200 and 'action="/admin/users/new"' in form.text
    assert 'href="/admin/users/new"' in owner_web.get("/admin/users").text

    created = owner_web.post(
        "/admin/users/new", {"name": " Luis  Pérez ", "email": "luis@example.com"}
    )
    assert created.status_code == 200 and "User created." in created.text
    link = welcome_link_in(created.text)
    # Shown once, never kept in the cookie.
    assert link.rsplit("=", 1)[1] not in " ".join(owner_web.client.cookies.values())

    luis = make_dashboard()
    luis.open_sign_in_link(link)
    account = luis.account()
    assert account is not None and account.name == "Luis Pérez"
    assert account.email == "luis@example.com" and not account.is_admin and not account.is_pending
    assert f'href="/admin/users/{account.id}"' in owner_web.get("/admin/users").text
    # The link works once.
    again = make_dashboard()
    again.open_sign_in_link(link)
    assert again.account() is None


def test_a_new_user_needs_a_name_and_a_real_looking_email(owner_web) -> None:
    nameless = owner_web.post("/admin/users/new", {"name": "  ", "email": ""})
    assert nameless.status_code == 400 and "Write a name" in nameless.text

    typo = owner_web.post("/admin/users/new", {"name": "Luis", "email": "luis@example"})
    assert typo.status_code == 400 and "is not a valid email address" in typo.text
    # What was typed stays in the form.
    assert 'value="Luis"' in typo.text


def test_admins_edit_a_user(owner_web, make_dashboard) -> None:
    created = owner_web.post("/admin/users/new", {"name": "Luis", "email": ""})
    luis = make_dashboard()
    luis.open_sign_in_link(welcome_link_in(created.text))
    luis_id = luis.account().id

    saved = owner_web.post(
        f"/admin/users/{luis_id}", {"name": "Luis P.", "email": "lp@example.com"}
    )
    assert "Changes saved." in saved.text
    assert luis.account().name == "Luis P." and luis.account().email == "lp@example.com"

    # Google keeps the email of accounts that sign in with it.
    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana_id = ana.account().id
    page = owner_web.get(f"/admin/users/{ana_id}").text
    assert 'name="email"' in page and "disabled" in page
    owner_web.post(f"/admin/users/{ana_id}", {"name": "Ana M.", "email": "other@example.com"})
    assert ana.account().name == "Ana M." and ana.account().email == "ana@example.com"

    assert owner_web.get("/admin/users/9999").status_code == 404
    assert owner_web.post("/admin/users/9999", {"name": "X"}).status_code == 404


def test_only_the_main_admin_edits_other_admins(make_dashboard) -> None:
    boss = make_dashboard(admin_email=BOSS_EMAIL)
    boss.sign_in_with(google("boss", email=BOSS_EMAIL))
    boss.connect_telegram("300")
    ana = make_dashboard(admin_email=BOSS_EMAIL)
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")
    boss.post(f"/admin/users/{ana.account().id}/role", {"admin": "true"})
    boss_id = boss.account().id

    page = ana.get(f"/admin/users/{boss_id}").text
    assert "Only the main admin can edit other admins." in page
    assert f'action="/admin/users/{boss_id}"' not in page
    refused = ana.post(f"/admin/users/{boss_id}", {"name": "Not the boss"})
    assert refused.status_code == 403 and boss.account().name == "Boss"
    # Nor can she sign in as another admin.
    assert ana.post(f"/admin/users/{boss_id}/link").status_code == 403

    renamed = boss.post(f"/admin/users/{ana.account().id}", {"name": "Ana Admin"})
    assert "Changes saved." in renamed.text and ana.account().name == "Ana Admin"


def test_a_blocked_user_gets_no_sign_in_link(owner_web, make_dashboard) -> None:
    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana_id = ana.account().id

    made = owner_web.post(f"/admin/users/{ana_id}/link")
    assert "/?login=" in welcome_link_in(made.text)

    owner_web.post(f"/admin/users/{ana_id}/block", {"blocked": "true"})
    refused = owner_web.post(f"/admin/users/{ana_id}/link")
    assert refused.status_code == 400 and "Unblock Ana before" in refused.text


def test_admins_download_a_users_report_as_pdf_and_excel(owner_web) -> None:
    owner_web.post("/products", {"url": URL})
    owner_id = owner_web.account().id
    page = owner_web.get(f"/admin/users/{owner_id}").text
    assert "Laptop" in page and f'href="/admin/users/{owner_id}/report.pdf"' in page

    pdf = owner_web.get(f"/admin/users/{owner_id}/report.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    disposition = pdf.headers["content-disposition"]
    assert disposition.startswith("attachment;") and ".pdf" in disposition

    excel = owner_web.get(f"/admin/users/{owner_id}/report.xlsx")
    assert excel.status_code == 200 and "spreadsheetml" in excel.headers["content-type"]
    book = load_workbook(BytesIO(excel.content))
    assert book.sheetnames == ["Summary", "Products", "Price history", "Alerts"]
    products = book["Products"]
    assert products["B1"].value == "Photo" and len(products._images) == 1
    assert "Laptop" in [cell.value for cell in products["C"]]
    assert list(owner_web.photos.asked[-1].values()) == [PhotoSource(PHOTO, URL)]

    assert owner_web.get(f"/admin/users/{owner_id}/report.csv").status_code == 404
    assert owner_web.get("/admin/users/9999/report.pdf").status_code == 404


def test_reports_without_photos_leave_the_photo_column_out(owner_web) -> None:
    owner_web.post("/products", {"url": URL})
    owner_web.photos.missing.add(PHOTO)
    owner_id = owner_web.account().id

    book = load_workbook(BytesIO(owner_web.get(f"/admin/users/{owner_id}/report.xlsx").content))
    assert book["Products"]["B1"].value == "Product" and not book["Products"]._images
    assert owner_web.get(f"/admin/users/{owner_id}/report.pdf").content.startswith(b"%PDF")
    subscriptions = owner_web.get("/admin/subscriptions/report.xlsx")
    assert load_workbook(BytesIO(subscriptions.content))["Subscriptions"]["D1"].value == "Product"


def test_reports_follow_the_admins_language(owner_web) -> None:
    owner_web.client.cookies.set("pm_lang", "es")
    excel = owner_web.get("/admin/subscriptions/report.xlsx")
    book = load_workbook(BytesIO(excel.content))
    assert book.sheetnames[0] == ES["Summary"]


def test_admins_download_the_subscriptions_report(owner_web, make_dashboard) -> None:
    owner_web.post("/products", {"url": URL})
    page = owner_web.get("/admin/subscriptions").text
    assert 'href="/admin/subscriptions/report.xlsx"' in page

    pdf = owner_web.get("/admin/subscriptions/report.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "subscriptions-" in pdf.headers["content-disposition"]
    assert owner_web.get("/admin/subscriptions/report.xlsx").status_code == 200

    ana = make_dashboard()
    ana.sign_in_with(google("ana"))
    ana.connect_telegram("200")
    assert ana.get("/admin/subscriptions/report.pdf").status_code == 403
    assert ana.get(f"/admin/users/{ana.account().id}/report.pdf").status_code == 403
    assert ana.get("/admin/users/new").status_code == 403
    assert ana.post("/admin/users/new", {"name": "Hacker"}).status_code == 403


def test_someone_adding_products_too_fast_is_asked_to_wait(make_dashboard) -> None:
    web = make_dashboard(max_products_per_user=50)
    web.sign_in_with(google("ana"))
    for number in range(6):
        web.post("/products", {"url": f"{URL}?n={number}", "skip_check": "true"})

    refused = web.post("/products", {"url": f"{URL}?n=6", "skip_check": "true"})

    assert refused.status_code == 429 and "too fast" in refused.text
    with web.sessions() as session:
        assert len(ProductRepository(session).list_products()) == 6


def test_the_add_limit_follows_its_setting(make_dashboard) -> None:
    web = make_dashboard(adds_per_minute=2)
    web.sign_in_with(google("ana"))
    for number in range(2):
        web.post("/products", {"url": f"{URL}?n={number}", "skip_check": "true"})

    refused = web.post("/products", {"url": f"{URL}?n=2", "skip_check": "true"})

    assert refused.status_code == 429


async def test_the_dashboard_waits_for_a_render_no_longer_than_the_browser_service() -> None:
    shared = _SharedFetcher(Settings(browser_timeout_seconds=7, browser_fallback=False))
    async with shared() as fetcher:
        # Past one whole render (2 x 7 s), whoever added the product is told it is busy.
        assert fetcher._render_wait_seconds == 14  # type: ignore[attr-defined]
    await shared.aclose()
