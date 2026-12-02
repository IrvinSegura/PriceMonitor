"""Engine and session setup, and schema migrations with Alembic."""

import logging
from dataclasses import dataclass

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event, inspect, make_url
from sqlalchemy.orm import Session, sessionmaker

MIGRATIONS_LOCATION = "price_monitor.storage:migrations"
# Schema of versions 0.1 and 0.2, which created tables without Alembic.
BASELINE_REVISION = "0001"
# 10 kept open, up to 40 at once: AnyIO's default thread limit. Each of the dashboard and the
# monitor may open that many, well under PostgreSQL's default max_connections of 100.
_POOL = {"pool_size": 10, "max_overflow": 30}

logger = logging.getLogger(__name__)


class SchemaOutdatedError(RuntimeError):
    pass


@dataclass(frozen=True)
class SchemaStatus:
    current: str | None
    head: str
    unversioned_tables: bool  # tables from before migrations, without an alembic_version table

    @property
    def up_to_date(self) -> bool:
        return self.current == self.head


def create_session_factory(
    database_url: str, *, auto_migrate: bool = True
) -> sessionmaker[Session]:
    """Session factory for the database, upgrading its schema first when `auto_migrate` is on.

    Turn `auto_migrate` off when several processes share one database (Docker Compose does):
    then one `price-monitor db upgrade` runs the migrations and the rest only check."""
    url = make_url(database_url)
    # Up to one connection per worker thread: AnyIO's default 40 run the dashboard's database
    # work, and SQLAlchemy's default 15 would leave the rest waiting, then failing after 30 s.
    # SQLite keeps its own pools: it writes one at a time however many connections there are.
    pool = {} if url.get_backend_name() == "sqlite" else _POOL
    engine = create_engine(url, **pool)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _configure_sqlite)
    status = schema_status(engine)
    if not status.up_to_date:
        if not auto_migrate:
            engine.dispose()
            raise SchemaOutdatedError(
                f"The database schema is at revision {status.current or 'none'}, "
                f"this version needs {status.head}. Run: price-monitor db upgrade"
            )
        upgrade_database(database_url)
    return sessionmaker(engine, expire_on_commit=False)


def upgrade_database(database_url: str, revision: str = "head") -> None:
    config = _alembic_config(database_url)
    engine = create_engine(database_url)
    try:
        status = schema_status(engine)
    finally:
        engine.dispose()
    current = status.current or ("pre-migration tables" if status.unversioned_tables else "empty")
    logger.info("Upgrading the database schema from %s to %s", current, revision)
    if status.unversioned_tables:
        # The tables already match the baseline; running it would fail on "table exists".
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, revision)


def schema_status(engine: Engine) -> SchemaStatus:
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError("No migrations found in price_monitor/storage/migrations")
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
        unversioned = current is None and inspect(connection).has_table("products")
    return SchemaStatus(current=current, head=head, unversioned_tables=unversioned)


def _alembic_config(database_url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", MIGRATIONS_LOCATION)
    if database_url is not None:
        # An attribute, not a main option: the ini parser would choke on the `%` of
        # URL-encoded passwords.
        config.attributes["database_url"] = database_url
    return config


def _configure_sqlite(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    # SQLite ignores ON DELETE CASCADE unless foreign keys are switched on per connection.
    cursor.execute("PRAGMA foreign_keys=ON")
    # The monitor, the bot, the dashboard and the daily maintenance share one file: with the
    # write-ahead log readers never block the writer, and a writer waits for another one
    # instead of failing at once with "database is locked".
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, and far fewer disk syncs
    cursor.close()
