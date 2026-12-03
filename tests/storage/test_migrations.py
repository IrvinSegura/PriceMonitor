"""Schema migrations on SQLite, and on PostgreSQL when PM_TEST_POSTGRES_URL points to a
throwaway database (its tables are dropped), for example:

    docker compose -f compose.yaml -f compose.db-port.yaml up -d db
    docker compose exec db createdb -U price_monitor price_monitor_test
    PM_TEST_POSTGRES_URL=postgresql+psycopg://price_monitor:<POSTGRES_PASSWORD>@127.0.0.1:5432/price_monitor_test

compose.db-port.yaml publishes the database's port, which compose.yaml alone does not (5432,
or PM_POSTGRES_PORT). Use 127.0.0.1, not localhost: on Windows localhost tries IPv6 first
and Compose only publishes the port on IPv4, so the connection hangs.
"""

import os
import sqlite3
from decimal import Decimal

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import MetaData, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from fakes import track
from price_monitor.storage.database import (
    SchemaOutdatedError,
    _alembic_config,
    create_session_factory,
    schema_status,
    upgrade_database,
)
from price_monitor.storage.models import Base, utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.users import UserRepository

# Exactly what versions 0.1 and 0.2 created with metadata.create_all().
_PRE_MIGRATION_SCHEMA = """
CREATE TABLE products (
    id INTEGER NOT NULL, name VARCHAR(200) NOT NULL, url VARCHAR(2000) NOT NULL,
    css_selector VARCHAR(500), target_price_cents INTEGER, is_active BOOLEAN NOT NULL,
    created_at DATETIME NOT NULL, last_checked_at DATETIME, last_error VARCHAR(500),
    consecutive_failures INTEGER NOT NULL, PRIMARY KEY (id), UNIQUE (url)
);
CREATE TABLE price_observations (
    id INTEGER NOT NULL, product_id INTEGER NOT NULL, price_cents INTEGER NOT NULL,
    currency VARCHAR(3), source VARCHAR(20) NOT NULL, observed_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE CASCADE
);
CREATE INDEX ix_price_observations_product_id_observed_at
    ON price_observations (product_id, observed_at);
CREATE TABLE alerts (
    id INTEGER NOT NULL, product_id INTEGER NOT NULL, reasons VARCHAR(100) NOT NULL,
    price_cents INTEGER NOT NULL, message TEXT NOT NULL, created_at DATETIME NOT NULL,
    delivered_at DATETIME, PRIMARY KEY (id),
    FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE CASCADE
);
CREATE INDEX ix_alerts_delivered_at_created_at ON alerts (delivered_at, created_at);
CREATE INDEX ix_alerts_product_id ON alerts (product_id);
INSERT INTO products VALUES
    (1, 'Phone', 'https://store.example/phone', NULL, 999900, 1, '2026-09-01 10:00:00',
     NULL, NULL, 0);
INSERT INTO price_observations VALUES
    (1, 1, 1099900, 'MXN', 'json-ld', '2026-09-01 10:00:00'),
    (2, 1, 1049900, 'MXN', 'json-ld', '2026-09-02 10:00:00');
INSERT INTO alerts VALUES
    (1, 1, 'price_drop', 1049900, 'dropped', '2026-09-02 10:00:00', '2026-09-02 10:00:05');
"""

# Above the 32-bit INTEGER limit of 21,474,836.47: an apartment priced in Colombian pesos.
_BIG_PRICE = Decimal("450000000.00")

_POSTGRES_URL = os.environ.get("PM_TEST_POSTGRES_URL")


def _schema_drift(database_url: str) -> list:
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            return compare_metadata(MigrationContext.configure(connection), Base.metadata)
    finally:
        engine.dispose()


def _status(database_url: str):
    engine = create_engine(database_url)
    try:
        return schema_status(engine)
    finally:
        engine.dispose()


def _store_big_price(session_factory) -> None:
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product = track(
            session,
            name="Apartment",
            url="https://store.example/apartment",
            target_price=_BIG_PRICE,
        )
        owner_id = UserRepository(session).ensure_owner(None).id
        repository.record_observation(
            product, price=_BIG_PRICE, currency="COP", source="json-ld", observed_at=utcnow()
        )
        product_id = product.id
    with session_factory() as session:
        repository = ProductRepository(session)
        assert repository.latest_observation(product_id).price == _BIG_PRICE
        assert repository.get_subscription(owner_id, product_id).target_price == _BIG_PRICE


@pytest.fixture
def sqlite_url(tmp_path) -> str:
    return f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def postgres_url():
    if not _POSTGRES_URL:
        pytest.skip("set PM_TEST_POSTGRES_URL to run the PostgreSQL tests")
    _drop_everything(_POSTGRES_URL)
    yield _POSTGRES_URL
    _drop_everything(_POSTGRES_URL)


def _drop_everything(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            # Whatever tables are there, so a new migration never needs this list updated.
            existing = MetaData()
            existing.reflect(connection)
            existing.drop_all(connection)
    finally:
        engine.dispose()


# SQLite


def test_new_database_matches_the_models(sqlite_url) -> None:
    create_session_factory(sqlite_url)

    assert _status(sqlite_url).up_to_date
    assert _schema_drift(sqlite_url) == []


def test_pre_migration_database_is_adopted_without_losing_data(tmp_path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(_PRE_MIGRATION_SCHEMA)
    url = f"sqlite:///{path}"
    assert _status(url).unversioned_tables

    session_factory = create_session_factory(url)

    assert _status(url).up_to_date
    with session_factory() as session:
        repository = ProductRepository(session)
        assert repository.latest_observation(1).price == Decimal("10499.00")
        # Everything belonged to the single user of earlier versions: now the owner.
        owner = UserRepository(session).get(1)
        assert (owner.name, owner.is_admin, owner.telegram_chat_id) == ("Owner", True, None)
        assert repository.get_subscription(1, 1).target_price == Decimal("9999.00")
        assert len(repository.recent_alerts(1, user_id=1, limit=10)) == 1
    columns = {c["name"]: c for c in inspect(create_engine(url)).get_columns("subscriptions")}
    assert str(columns["target_price_cents"]["type"]) == "BIGINT"
    _store_big_price(session_factory)

    # Copying tables in batch mode must not have broken the cascade.
    with session_factory.begin() as session:
        ProductRepository(session).remove(1)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM price_observations").fetchone() == (1,)
        assert connection.execute("SELECT count(*) FROM alerts").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM subscriptions").fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_outdated_schema_is_reported_when_auto_migrate_is_off(sqlite_url) -> None:
    with pytest.raises(SchemaOutdatedError, match="db upgrade"):
        create_session_factory(sqlite_url, auto_migrate=False)

    upgrade_database(sqlite_url)

    create_session_factory(sqlite_url, auto_migrate=False)


def test_upgrade_is_idempotent(sqlite_url) -> None:
    upgrade_database(sqlite_url)
    upgrade_database(sqlite_url)

    assert _status(sqlite_url).up_to_date


def test_migrations_downgrade_and_upgrade_again(sqlite_url) -> None:
    upgrade_database(sqlite_url)
    config = _alembic_config(sqlite_url)

    command.downgrade(config, "base")
    assert set(inspect(create_engine(sqlite_url)).get_table_names()) == {"alembic_version"}

    command.upgrade(config, "head")
    assert _schema_drift(sqlite_url) == []


def test_target_already_met_before_0004_is_not_alerted_again(sqlite_url) -> None:
    config = _alembic_config(sqlite_url)
    command.upgrade(config, "0003")
    with create_engine(sqlite_url).begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products (id, name, url, target_price_cents, is_active, created_at,"
                " consecutive_failures, needs_browser) VALUES"
                " (1, 'Met', 'https://a.example/1', 1000, 1, '2026-09-01', 0, 0),"
                " (2, 'Above', 'https://a.example/2', 1000, 1, '2026-09-01', 0, 0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO price_observations (product_id, price_cents, currency, source,"
                " observed_at) VALUES (1, 2000, 'MXN', 'json-ld', '2026-09-01'),"
                " (1, 900, 'MXN', 'json-ld', '2026-09-02'),"
                " (2, 900, 'MXN', 'json-ld', '2026-09-01'),"
                " (2, 2000, 'MXN', 'json-ld', '2026-09-02')"
            )
        )

    command.upgrade(config, "head")

    with create_session_factory(sqlite_url)() as session:
        repository = ProductRepository(session)
        assert repository.get_subscription(1, 1).target_notified  # alerted under the old rule
        assert not repository.get_subscription(1, 2).target_notified


@pytest.mark.parametrize("database", ["sqlite_url", "postgres_url"])
def test_users_migration_hands_existing_products_to_the_owner(request, database) -> None:
    database_url = request.getfixturevalue(database)
    config = _alembic_config(database_url)
    command.upgrade(config, "0004")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products (id, name, url, target_price_cents, is_active,"
                " target_notified, created_at, consecutive_failures, needs_browser) VALUES"
                " (1, 'Lamp', 'https://a.example/1', 50000, false, true, '2026-09-01', 0, false)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO alerts (product_id, reasons, price_cents, message, created_at)"
                " VALUES (1, 'target_reached', 49000, 'Lamp', '2026-09-02')"
            )
        )

    command.upgrade(config, "head")

    session_factory = create_session_factory(database_url)
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        subscription = repository.get_subscription(1, 1)
        assert subscription.target_price == Decimal("500.00")
        assert (subscription.is_active, subscription.target_notified) == (False, True)
        assert repository.recent_alerts(1, user_id=1, limit=5)[0].user_id == 1
        # A second user's target does not survive going back to one user.
        ana = UserRepository(session).add(name="Ana", chat_id="200")
        repository.subscribe(ana.id, repository.get(1), target_price=Decimal("10"))
    session_factory.kw["bind"].dispose()

    command.downgrade(config, "0004")
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT target_price_cents, is_active, target_notified FROM products")
        ).one()
    engine.dispose()
    assert tuple(row) == (50000, False, True)


@pytest.mark.parametrize("database", ["sqlite_url", "postgres_url"])
def test_0008_dates_the_failure_streaks_already_under_way(request, database) -> None:
    database_url = request.getfixturevalue(database)
    config = _alembic_config(database_url)
    command.upgrade(config, "0007")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products (id, name, url, created_at, last_checked_at,"
                " consecutive_failures, needs_browser) VALUES"
                " (1, 'Broken', 'https://a.example/1', '2026-09-01', '2026-09-05 08:00', 3, false),"
                " (2, 'Fine', 'https://a.example/2', '2026-09-01', '2026-09-05 08:00', 0, false),"
                " (3, 'Never read', 'https://a.example/3', '2026-09-01', NULL, 2, false)"
            )
        )

    command.upgrade(config, "0008")
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, failing_since FROM products ORDER BY id")).all()
    assert [(id_, str(since)[:16] if since else None) for id_, since in rows] == [
        (1, "2026-09-05 08:00"),  # failing since no later than its last failed check
        (2, None),
        (3, None),  # never checked: the checker dates it from its next failure
    ]

    command.downgrade(config, "0007")
    columns = {column["name"] for column in inspect(engine).get_columns("products")}
    engine.dispose()
    assert "failing_since" not in columns and "suspect_since" not in columns


def test_users_migration_on_an_empty_database_creates_nobody(sqlite_url) -> None:
    upgrade_database(sqlite_url)

    with create_engine(sqlite_url).connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar() == 0


# PostgreSQL


def test_postgres_new_database_matches_the_models(postgres_url) -> None:
    session_factory = create_session_factory(postgres_url)

    assert _schema_drift(postgres_url) == []
    _store_big_price(session_factory)


def test_postgres_cascade_and_round_trip(postgres_url) -> None:
    session_factory = create_session_factory(postgres_url)
    _store_big_price(session_factory)
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        product_id = repository.list_products()[0].id
        repository.remove(product_id)
    with session_factory() as session:
        assert ProductRepository(session).history(product_id, limit=10) == []
    session_factory.kw["bind"].dispose()

    config = _alembic_config(postgres_url)
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    assert _schema_drift(postgres_url) == []


@pytest.mark.parametrize("database", ["sqlite_url", "postgres_url"])
def test_sign_in_migration_keeps_users_and_blocks_unapproved_ones_going_back(
    request, database
) -> None:
    database_url = request.getfixturevalue(database)
    config = _alembic_config(database_url)
    command.upgrade(config, "0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (telegram_chat_id, name, is_admin, is_blocked, created_at)"
                " VALUES ('100', 'Owner', true, false, '2026-09-01'),"
                " ('200', 'Ana', false, false, '2026-09-01')"
            )
        )

    command.upgrade(config, "0006")

    session_factory = create_session_factory(database_url)
    with session_factory.begin() as session:
        users = UserRepository(session)
        owner, ana = users.get(1), users.get(2)
        # Everyone who had an account keeps it, approved.
        assert (owner.is_pending, ana.is_pending, owner.oidc_subject) == (False, False, None)
        users.add(name="Lu", chat_id=None, is_pending=True, identity=("google", "sub-lu"))
    with pytest.raises(IntegrityError), session_factory.begin() as session:
        UserRepository(session).add(name="Twin", chat_id=None, identity=("google", "sub-lu"))
    session_factory.kw["bind"].dispose()

    command.downgrade(config, "0005")
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT name, is_blocked FROM users ORDER BY id")).all()
    engine.dispose()
    # Lu's request was never approved: she must not get in through an older version.
    assert [tuple(row) for row in rows] == [("Owner", False), ("Ana", False), ("Lu", True)]
