"""Alembic environment. Runs from `price-monitor db upgrade`, from the automatic upgrade on
start-up, or from the `alembic` command with the alembic.ini at the project root."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, create_engine, pool

from price_monitor.storage.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata


def _database_url() -> str:
    # Passed in by price_monitor.storage.database; the `alembic` command falls back to the
    # app settings.
    url = config.attributes.get("database_url") or config.get_main_option("sqlalchemy.url")
    if url:
        return url
    from price_monitor.config import get_settings

    return get_settings().database_url


def _configure(**options) -> None:
    context.configure(
        target_metadata=target_metadata,
        # SQLite can't ALTER most things; batch mode copies the table instead.
        render_as_batch=True,
        compare_type=True,
        **options,
    )


def run_migrations_offline() -> None:
    _configure(url=_database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # A dedicated engine without the app's connect hook: SQLite batch mode drops and recreates
    # tables, and with foreign keys on, dropping `products` would cascade-delete all history.
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            _run(connection)
    finally:
        engine.dispose()


def _run(connection: Connection) -> None:
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
