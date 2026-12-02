"""Accounts: registration, invites, the owner and dashboard sign-in."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from price_monitor.services import accounts
from price_monitor.services.accounts import RegistrationError
from price_monitor.storage.models import AuthToken, Invite
from price_monitor.storage.users import LINK, SIGN_IN_LINK, UserNotFoundError, hash_secret

DAY = timedelta(days=1)


def _register(sessions, chat_id: str, *, code: str | None = None, registration="invite"):
    return accounts.register(
        sessions,
        chat_id=chat_id,
        name=f"User {chat_id}",
        invite_code=code,
        registration=registration,
    )


def _sign_in_token(sessions, account) -> str:
    return accounts.create_sign_in_link(sessions, account, "https://dash.example").split("login=")[
        1
    ]


def test_the_owner_is_linked_to_the_configured_chat(session_factory) -> None:
    local = accounts.ensure_owner(session_factory, None)  # the CLI before Telegram is set up
    assert local.is_admin and local.chat_id is None

    linked = accounts.ensure_owner(session_factory, "100")
    assert linked.id == local.id and linked.chat_id == "100"
    assert accounts.ensure_owner(session_factory, "100").id == local.id


def test_a_registered_user_named_in_the_settings_becomes_admin(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    ana = _register(session_factory, "200", registration="open")
    assert not ana.is_admin

    assert accounts.ensure_owner(session_factory, "200").id == ana.id
    assert accounts.account_for_chat(session_factory, "200").is_admin


def test_registration_needs_a_valid_invite(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    with pytest.raises(RegistrationError, match="private"):
        _register(session_factory, "200")

    code = accounts.create_invite(session_factory, owner)
    ana = _register(session_factory, "200", code=code)
    assert _register(session_factory, "200").id == ana.id  # already registered: no invite needed
    with pytest.raises(RegistrationError, match="already used"):
        _register(session_factory, "300", code=code)

    with session_factory() as session:
        invite = session.scalars(select(Invite)).one()
        assert invite.used_by_id == ana.id
        assert invite.code_hash == hash_secret(code)  # the code itself is never stored


def test_an_expired_invite_is_refused(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    code = accounts.create_invite(session_factory, owner)
    with session_factory.begin() as session:
        session.scalars(select(Invite)).one().expires_at -= accounts.INVITE_LIFETIME + DAY

    with pytest.raises(RegistrationError, match="expired"):
        _register(session_factory, "200", code=code)


def test_invite_links() -> None:
    assert accounts.invite_link("my_bot", "abc") == "https://t.me/my_bot?start=abc"
    assert accounts.invite_link(None, "abc") == "/start abc"


def test_a_sign_in_link_works_once(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    link = accounts.create_sign_in_link(session_factory, owner, "https://dash.example/")
    assert link.startswith("https://dash.example/?login=")
    token = link.split("login=")[1]

    session_token, account = accounts.start_session(session_factory, token, lifetime=DAY)
    assert account.id == owner.id
    assert accounts.account_for_session(session_factory, session_token).id == owner.id
    assert accounts.start_session(session_factory, token, lifetime=DAY) is None


def test_a_sign_in_link_expires(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    token = _sign_in_token(session_factory, owner)
    with session_factory.begin() as session:
        link = session.scalars(select(AuthToken).where(AuthToken.kind == SIGN_IN_LINK)).one()
        link.expires_at -= accounts.SIGN_IN_LINK_LIFETIME + DAY

    assert accounts.start_session(session_factory, token, lifetime=DAY) is None


def test_a_sign_in_token_is_not_a_session_and_vice_versa(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    token = _sign_in_token(session_factory, owner)

    assert accounts.account_for_session(session_factory, token) is None
    session_token, _ = accounts.start_session(session_factory, token, lifetime=DAY)
    assert accounts.start_session(session_factory, session_token, lifetime=DAY) is None
    assert accounts.account_for_session(session_factory, "made-up") is None


def test_sessions_end_on_sign_out_and_expiry(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")

    def new_session() -> str:
        token = _sign_in_token(session_factory, owner)
        return accounts.start_session(session_factory, token, lifetime=DAY)[0]

    first, second = new_session(), new_session()
    accounts.end_session(session_factory, first)
    assert accounts.account_for_session(session_factory, first) is None
    assert accounts.account_for_session(session_factory, second) is not None

    _sign_in_token(session_factory, owner)  # an unused link is revoked but is no session
    assert accounts.end_all_sessions(session_factory, owner) == 1
    assert accounts.account_for_session(session_factory, second) is None

    third = new_session()
    with session_factory.begin() as session:
        stored = session.scalars(
            select(AuthToken).where(AuthToken.token_hash == hash_secret(third))
        ).one()
        stored.expires_at -= 2 * DAY
    assert accounts.account_for_session(session_factory, third) is None


def test_blocking_ends_sessions_and_spares_admins(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    ana = _register(session_factory, "200", registration="open")
    session_token, _ = accounts.start_session(
        session_factory, _sign_in_token(session_factory, ana), lifetime=DAY
    )

    assert accounts.set_blocked(session_factory, ana.id, blocked=True).is_blocked
    assert accounts.account_for_session(session_factory, session_token) is None
    later = _sign_in_token(session_factory, ana)
    assert accounts.start_session(session_factory, later, lifetime=DAY) is None

    assert not accounts.set_blocked(session_factory, ana.id, blocked=False).is_blocked
    with pytest.raises(accounts.RoleError, match="Admins"):
        accounts.set_blocked(session_factory, owner.id, blocked=True)
    with pytest.raises(UserNotFoundError, match="No user with id 99"):
        accounts.set_blocked(session_factory, 99, blocked=True)


# Google sign-in and connecting Telegram


def _google(sessions, subject: str = "sub-lu", *, registration="approval", email="lu@example.com"):
    return accounts.sign_in_with_identity(
        sessions,
        provider="google",
        subject=subject,
        email=email,
        name="Lu",
        registration=registration,
    )


@pytest.mark.parametrize(
    ("registration", "pending"), [("approval", True), ("invite", True), ("open", False)]
)
def test_the_first_google_sign_in_creates_the_account(
    session_factory, registration, pending
) -> None:
    lu = _google(session_factory, registration=registration)

    assert (lu.name, lu.email, lu.provider, lu.chat_id) == ("Lu", "lu@example.com", "google", None)
    assert lu.is_pending is pending
    # The same identity is the same account; only the subject counts, not the email.
    assert _google(session_factory, email="new@example.com").id == lu.id
    assert accounts.account_for_identity(session_factory, "google", "sub-lu").email == (
        "new@example.com"
    )
    assert _google(session_factory, "sub-other", email="new@example.com").id != lu.id


def test_a_link_code_connects_a_new_chat_once(session_factory) -> None:
    lu = _google(session_factory)
    code = accounts.create_link_code(session_factory, lu)
    assert accounts.is_link_code(code) and len(code) <= 64  # Telegram's /start limit

    asked = accounts.connect_chat(session_factory, code, chat_id="300")
    assert asked.new_chat and asked.to_confirm == "lu@example.com" and asked.verified
    assert accounts.account_for_chat(session_factory, "300") is None  # nothing connected yet

    connected = accounts.connect_chat(session_factory, code, chat_id="300", confirmed=True)

    assert not connected.merged
    assert connected.account.id == lu.id and connected.account.chat_id == "300"
    with pytest.raises(accounts.LinkError, match="already used"):
        accounts.connect_chat(session_factory, code, chat_id="301", confirmed=True)
    with session_factory() as session:
        stored = session.scalars(select(AuthToken).where(AuthToken.kind == LINK)).one()
        assert stored.token_hash == hash_secret(code)  # the code itself is never stored


def test_a_link_code_expires(session_factory) -> None:
    code = accounts.create_link_code(session_factory, _google(session_factory))
    with session_factory.begin() as session:
        stored = session.scalars(select(AuthToken).where(AuthToken.kind == LINK)).one()
        stored.expires_at -= accounts.LINK_CODE_LIFETIME + DAY

    with pytest.raises(accounts.LinkError, match="expired"):
        accounts.connect_chat(session_factory, code, chat_id="300")


def test_link_codes_and_other_tokens_do_not_mix(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    sign_in_token = _sign_in_token(session_factory, owner)
    invite = accounts.create_invite(session_factory, owner)
    assert not accounts.is_link_code(sign_in_token) and not accounts.is_link_code(invite)

    with pytest.raises(accounts.LinkError):
        accounts.connect_chat(
            session_factory, accounts.LINK_CODE_PREFIX + sign_in_token, chat_id="300"
        )
    code = accounts.create_link_code(session_factory, _google(session_factory))
    assert accounts.start_session(session_factory, code, lifetime=DAY) is None


def test_a_chat_with_an_account_gets_the_google_identity(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    lu = _google(session_factory)
    code = accounts.create_link_code(session_factory, lu)

    # Nothing is joined until the chat confirms: the code may come from someone else.
    asked = accounts.connect_chat(session_factory, code, chat_id="100")
    assert not asked.merged and asked.to_confirm == "lu@example.com"
    assert asked.account.id == owner.id and asked.account.email is None
    assert accounts.find_account(session_factory, lu.id) is not None

    connected = accounts.connect_chat(session_factory, code, chat_id="100", confirmed=True)

    assert connected.merged and connected.account.id == owner.id
    assert connected.account.email == "lu@example.com" and connected.account.is_admin
    assert accounts.account_for_identity(session_factory, "google", "sub-lu").id == owner.id
    assert accounts.find_account(session_factory, lu.id) is None  # the empty account is gone


def _facebook(sessions, *, email: str = "owner@example.com"):
    return accounts.sign_in_with_identity(
        sessions,
        provider="facebook",
        subject="fb-mallory",
        email=email,
        name="Mallory",
        registration="open",
    )


def test_an_unverified_email_is_never_shown_as_who_joins(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    _register(session_factory, "300", registration="open")
    code = accounts.create_link_code(session_factory, _facebook(session_factory))

    asked = accounts.connect_chat(session_factory, code, chat_id="300")

    # Facebook does not vouch for the email, so the chat is shown the name, flagged.
    assert (asked.to_confirm, asked.provider, asked.verified) == ("Mallory", "facebook", False)


def test_an_admin_is_only_joined_to_a_verified_sign_in(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    code = accounts.create_link_code(session_factory, _facebook(session_factory))

    with pytest.raises(accounts.LinkError, match="only be joined to a Google"):
        accounts.connect_chat(session_factory, code, chat_id="100", confirmed=True)


def test_making_someone_an_admin_revokes_their_unused_links(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    lu = _register(session_factory, "300", registration="open")
    unused_link = _sign_in_token(session_factory, lu)
    started = accounts.start_session(
        session_factory, _sign_in_token(session_factory, lu), lifetime=DAY
    )
    assert started is not None
    session_token = started[0]

    accounts.set_admin(session_factory, owner, lu.id, admin=True, admin_email="", owner_chat="100")

    assert accounts.start_session(session_factory, unused_link, lifetime=DAY) is None
    # The session already open is kept: only the links made for a regular user go.
    assert accounts.account_for_session(session_factory, session_token) is not None


def test_joining_keeps_an_approval_given_to_either_account(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    waiting = _register(session_factory, "300", registration="approval")  # /start, never approved
    assert waiting.is_pending
    lu = accounts.approve(session_factory, _google(session_factory).id)  # approved on the web

    connected = accounts.connect_chat(
        session_factory,
        accounts.create_link_code(session_factory, lu),
        chat_id="300",
        confirmed=True,
    )

    assert connected.merged and connected.account.id == waiting.id
    assert not connected.account.is_pending


def test_joining_a_welcome_link_account_adds_no_sign_in(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    chat = _register(session_factory, "300", registration="open")
    made = accounts.create_user(session_factory, name="Lu", email="lu@example.com")

    connected = accounts.connect_chat(
        session_factory,
        accounts.create_link_code(session_factory, made),
        chat_id="300",
        confirmed=True,
    )

    assert connected.merged and connected.account.id == chat.id
    assert connected.account.email == "lu@example.com"  # kept as a note
    assert accounts.account_for_identity(session_factory, "google", "sub-lu") is None


def test_accounts_are_never_joined_when_it_would_lose_something(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    first = _google(session_factory, "sub-first")
    accounts.connect_chat(
        session_factory,
        accounts.create_link_code(session_factory, first),
        chat_id="100",
        confirmed=True,
    )

    # The owner already signs in with another Google account.
    second = _google(session_factory, "sub-second")
    with pytest.raises(accounts.LinkError, match="already signs in"):
        accounts.connect_chat(
            session_factory,
            accounts.create_link_code(session_factory, second),
            chat_id="100",
            confirmed=True,
        )

    # An account that already has a chat is not moved to another one.
    accounts.connect_chat(
        session_factory,
        accounts.create_link_code(session_factory, second),
        chat_id="300",
        confirmed=True,
    )
    with pytest.raises(accounts.LinkError, match="another Telegram chat"):
        accounts.connect_chat(
            session_factory,
            accounts.create_link_code(session_factory, second),
            chat_id="301",
            confirmed=True,
        )


def test_approval_and_rejection(session_factory) -> None:
    accounts.ensure_owner(session_factory, "100")
    lu = _register(session_factory, "200", registration="approval")
    assert lu.is_pending
    assert accounts.admin_chats(session_factory) == ["100"]

    assert not accounts.approve(session_factory, lu.id).is_pending
    with pytest.raises(UserNotFoundError, match="not waiting"):
        accounts.approve(session_factory, lu.id)

    ana = _register(session_factory, "300", registration="approval")
    rejected = accounts.reject(session_factory, ana.id)
    assert rejected.is_blocked and not rejected.is_pending
    # Asking again does not make a new request.
    assert _register(session_factory, "300", registration="approval").is_blocked
    assert not accounts.set_blocked(session_factory, ana.id, blocked=False).is_blocked


def test_an_invite_skips_approval(session_factory) -> None:
    owner = accounts.ensure_owner(session_factory, "100")
    code = accounts.create_invite(session_factory, owner)

    assert not _register(session_factory, "200", code=code, registration="approval").is_pending
    with pytest.raises(RegistrationError, match="already used"):
        _register(session_factory, "300", code=code, registration="approval")
