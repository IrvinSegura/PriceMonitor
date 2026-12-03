import pytest
from sqlalchemy.orm import Session, sessionmaker

from fakes import FakeNotifier, FakePageSource
from price_monitor.config import Settings, get_settings
from price_monitor.storage.database import create_session_factory


@pytest.fixture(autouse=True)
def _ignore_dotenv(monkeypatch, tmp_path):
    """Tests never read the developer's .env: it may hold a real bot token and chat ID,
    and a test would then message that chat or use that database."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in (
        "PM_TELEGRAM_BOT_TOKEN",
        "PM_TELEGRAM_CHAT_ID",
        "PM_DATABASE_URL",
        # Set inside the Compose containers: the tests run their own browser service.
        "PM_BROWSER_SERVICE_TOKEN",
        "PM_BROWSER_SERVICE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    # The daily maintenance backs up into PM_BACKUP_DIR, "backups" by default.
    monkeypatch.setenv("PM_BACKUP_DIR", str(tmp_path / "backups"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def session_factory(tmp_path) -> sessionmaker[Session]:
    """A fresh SQLite database, migrated to the latest schema."""
    factory = create_session_factory(f"sqlite:///{tmp_path / 'test.db'}")
    yield factory
    factory.kw["bind"].dispose()


@pytest.fixture
def source() -> FakePageSource:
    return FakePageSource()


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()
