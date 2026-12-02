"""Application settings, read from environment variables prefixed with PM_ or from a .env file."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from price_monitor.core.insights import InsightRules
from price_monitor.services.rate_limit import DEFAULT_ADDS_PER_MINUTE

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# Sign-in providers the dashboard knows (their endpoints are in web/auth.py).
GOOGLE = "google"
FACEBOOK = "facebook"
PROVIDER_LABELS = {GOOGLE: "Google", FACEBOOK: "Facebook"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PM_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///price_monitor.db"
    # Upgrade the schema on start-up. Turn off when several processes share the database
    # and run `price-monitor db upgrade` once instead (Docker Compose does).
    auto_migrate: bool = True

    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    # Let the chat above manage products with /add, /list... while `run` is running.
    telegram_commands: bool = True

    # The bot's @username, for the "Connect Telegram" links the dashboard shows. Optional:
    # without it the dashboard asks Telegram (getMe) and remembers the answer.
    telegram_bot_username: str | None = None

    # Who gets an account. The chat in PM_TELEGRAM_CHAT_ID is always the owner and an admin.
    # open: anyone who starts the bot or signs in with Google or Facebook gets an account.
    # approval: anyone can ask, from the bot or the dashboard; an admin approves each one.
    # invite: the bot only lets in people with an admin's /invite link; dashboard sign-ups
    #   wait for an admin's approval.
    registration: Literal["approval", "invite", "open"] = "approval"
    # The main admin: the account that signs in with Google as this email. It is always an
    # admin, and it alone gives or takes the admin role; every new account is a regular
    # user. Without it, the owner's chat (PM_TELEGRAM_CHAT_ID) is the main admin.
    admin_email: str = ""
    # Products one user can track; admins have no limit.
    max_products_per_user: int = Field(default=50, ge=1)
    # Products one user may add a minute, from the dashboard and the bot each; admins have no
    # limit. Each add reads a store's page, maybe in one of the few shared browser pages.
    adds_per_minute: int = Field(default=DEFAULT_ADDS_PER_MINUTE, ge=1)
    # What the Telegram bot writes in: its replies, the price alerts and every notice.
    bot_language: Literal["en", "es"] = "es"

    # Hide the dashboard's add / edit / remove controls, for a dashboard others can see.
    dashboard_read_only: bool = False
    # Where the dashboard is reached: the bot's /login links point here, Google and Facebook
    # send people back to it + /oauth2callback, and an https:// address makes its cookies
    # Secure.
    dashboard_url: str = "http://localhost:8501"
    dashboard_session_days: int = Field(default=30, ge=1)

    # "Sign in with Google / Facebook" on the dashboard: an OAuth client from Google Cloud
    # Console and an app from Meta for Developers, both with the redirect URI
    # PM_DASHBOARD_URL + /oauth2callback. Each one is on when both of its values are set.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    facebook_client_id: str | None = None
    facebook_client_secret: SecretStr | None = None
    # Signs the dashboard's small state cookie (sign-in in progress, form protection, notices).
    # Any long random string; without it one is made up at start-up, which only means a
    # sign-in that is half done during a restart has to start over.
    auth_cookie_secret: SecretStr | None = None

    check_interval_minutes: int = Field(default=60, ge=1)
    # Tell the people tracking a product in Telegram once it fails this many checks in a row
    # (one failure is often a hiccup), and again when it can be read once more.
    failure_alert_after: int = Field(default=3, ge=1)
    # A product whose price can't be read for this many days in a row is paused, and the
    # people tracking it are told. Until then a failing product is checked less and less
    # often, down to once a day.
    pause_failing_after_days: int = Field(default=30, ge=1)
    # Every check is kept this many days; older checks that only repeat the price before
    # them are deleted once a day, which changes no chart or comparison.
    history_detail_days: int = Field(default=90, ge=1)
    # The daily maintenance backs the database up here (relative to where the monitor runs)
    # and keeps the newest `backup_keep`. Empty turns it off, as Docker Compose does: its
    # `backup` service dumps PostgreSQL with the server's own pg_dump instead.
    backup_dir: str = "backups"
    backup_keep: int = Field(default=14, ge=1)
    # A dead man's switch: fetched after every round of checks. The service behind it
    # (healthchecks.io, Uptime Kuma, Better Stack...) alerts you when the pings stop, even
    # when the whole server is down. Secret: it holds the service's token.
    heartbeat_url: SecretStr | None = None
    # Exit when a round of checks hangs past the watchdog's limit, so a restart policy
    # (Docker's `restart: unless-stopped`) starts a fresh monitor. Off when nothing
    # restarts the process.
    exit_when_stuck: bool = False
    drop_alert_percent: Decimal = Field(default=Decimal("5"), gt=0, lt=100)

    # Fake discount detection (see insights.py).
    reference_window_days: int = Field(default=60, ge=7)
    min_history_days: int = Field(default=7, ge=1)
    inflation_lookback_days: int = Field(default=14, ge=1)
    inflation_percent: Decimal = Field(default=Decimal("10"), gt=0)
    suspicious_drop_percent: Decimal = Field(default=Decimal("80"), gt=0, le=100)
    suspicious_rise_percent: Decimal = Field(default=Decimal("300"), gt=0)

    user_agent: str = DEFAULT_USER_AGENT
    request_timeout_seconds: float = Field(default=20.0, gt=0)
    max_concurrent_requests: int = Field(default=4, ge=1)
    min_seconds_between_same_host: float = Field(default=3.0, ge=0)
    max_fetch_attempts: int = Field(default=3, ge=1)
    respect_robots_txt: bool = True
    # Product URLs come from users, so by default the monitor never downloads from private,
    # loopback or link-local addresses (your router, the database container...).
    allow_private_addresses: bool = False

    # Headless browser for prices built with JavaScript (needs the `browser` extra).
    browser_fallback: bool = True
    browser_timeout_seconds: float = Field(default=30.0, gt=0)
    max_browser_pages: int = Field(default=2, ge=1)
    # compose.yaml passes the browser service only the settings that shape a render: one added
    # here that does must be added to its `browser` service's list too.
    # Chromium's own sandbox around the pages it renders. Docker's default seccomp profile
    # blocks the namespaces it needs, so compose.yaml uses deploy/chrome-seccomp.json.
    browser_sandbox: bool = True
    # Render in the browser service (`price-monitor browser-service`) at this address instead
    # of starting Chromium in this process. Docker Compose runs it in a container of its own,
    # without the database or any secret.
    browser_service_url: str | None = None

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def redirect_uri(self) -> str:
        """Where the sign-in provider sends people back to; it must be registered there."""
        return f"{self.dashboard_url.rstrip('/')}/oauth2callback"

    def sign_in_providers(self) -> dict[str, tuple[str, str]]:
        """The sign-in providers that are configured: name -> (client ID, client secret)."""
        clients = {
            GOOGLE: (self.google_client_id, self.google_client_secret),
            FACEBOOK: (self.facebook_client_id, self.facebook_client_secret),
        }
        return {
            name: (client_id, secret.get_secret_value())
            for name, (client_id, secret) in clients.items()
            if client_id and secret
        }

    @model_validator(mode="after")
    def _history_fits_the_window(self) -> "Settings":
        # Otherwise no product ever has enough history, and fake discounts are never caught.
        if self.min_history_days > self.reference_window_days:
            raise ValueError("PM_MIN_HISTORY_DAYS must not be more than PM_REFERENCE_WINDOW_DAYS")
        return self

    @property
    def secure_cookies(self) -> bool:
        return self.dashboard_url.startswith("https://")

    def insight_rules(self) -> InsightRules:
        return InsightRules(
            reference_window_days=self.reference_window_days,
            min_history_days=self.min_history_days,
            inflation_lookback_days=self.inflation_lookback_days,
            inflation_percent=self.inflation_percent,
            discount_percent=self.drop_alert_percent,
            suspicious_drop_percent=self.suspicious_drop_percent,
            suspicious_rise_percent=self.suspicious_rise_percent,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
