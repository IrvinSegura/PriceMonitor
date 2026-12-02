import sqlite3
import subprocess
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from price_monitor.config import Settings
from price_monitor.services import backups
from price_monitor.services.backups import BackupError, back_up
from price_monitor.services.maintenance import run_maintenance_if_due
from price_monitor.services.watchdog import monitor_health
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import ProductRepository
from price_monitor.storage.status import BACKUP, StatusRepository
from price_monitor.storage.users import UserRepository


def settings_for(tmp_path: Path, **overrides) -> Settings:
    values = {
        "database_url": f"sqlite:///{tmp_path / 'test.db'}",
        "backup_dir": str(tmp_path / "backups"),
        **overrides,
    }
    return Settings(**values)


# The daily maintenance


def test_maintenance_runs_once_a_day(session_factory, tmp_path) -> None:
    settings = settings_for(tmp_path)
    now = utcnow()

    first = run_maintenance_if_due(session_factory, settings, now=now)
    assert first is not None and first.backup is not None and first.backup.is_file()
    assert run_maintenance_if_due(session_factory, settings, now=now + timedelta(hours=1)) is None
    # An hourly round that comes a minute early still counts as a day later.
    later = now + timedelta(hours=23, minutes=59)
    assert run_maintenance_if_due(session_factory, settings, now=later) is not None


def test_maintenance_compacts_history_and_deletes_dead_sign_ins(session_factory, tmp_path) -> None:
    now = utcnow()
    with session_factory.begin() as session:
        product = ProductRepository(session).add(name="Laptop", url="https://store.example/p/1")
        for days in (200, 199, 198):
            ProductRepository(session).record_observation(
                product,
                price=Decimal("100"),
                currency="MXN",
                source="json-ld",
                observed_at=now - timedelta(days=days),
            )
        users = UserRepository(session)
        owner = users.add(name="Owner", chat_id="100", is_admin=True)
        expired = now - timedelta(days=2)
        users.create_token(owner, kind="session", lifetime=timedelta(days=1), now=expired)
        live = users.create_token(owner, kind="session", lifetime=timedelta(days=30), now=now)
        users.create_invite(owner, lifetime=timedelta(days=1), now=expired)
        users.create_invite(owner, lifetime=timedelta(days=7), now=now)

    report = run_maintenance_if_due(session_factory, settings_for(tmp_path), now=now)

    assert report is not None
    assert (report.compacted, report.expired_sign_ins) == (2, 2)
    with session_factory() as session:
        assert UserRepository(session).find_token(live, kind="session", now=now) is not None


def test_a_failing_backup_is_reported_and_shown_overdue(session_factory, tmp_path) -> None:
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the folder should be")
    settings = settings_for(tmp_path, backup_dir=str(blocked))
    now = utcnow()

    report = run_maintenance_if_due(session_factory, settings, now=now)

    assert report is not None and report.backup is None
    assert report.backup_error and "Cannot create the backup folder" in report.backup_error
    health = monitor_health(session_factory, settings, now=now + timedelta(minutes=15))
    assert health.backup_overdue and health.last_backup is None


def test_without_a_backup_folder_nothing_is_backed_up(session_factory, tmp_path) -> None:
    settings = settings_for(tmp_path, backup_dir="")
    now = utcnow()

    report = run_maintenance_if_due(session_factory, settings, now=now)

    assert report is not None and report.backup is None and report.backup_error is None
    assert not monitor_health(session_factory, settings, now=now + timedelta(days=5)).backup_overdue


# Backups


def test_sqlite_backups_are_working_copies_and_only_the_newest_stay(
    session_factory, tmp_path
) -> None:
    with session_factory.begin() as session:
        ProductRepository(session).add(name="Laptop", url="https://store.example/p/1")
        StatusRepository(session).set(BACKUP, utcnow())
    folder = tmp_path / "backups"
    folder.mkdir()
    (folder / "before-upgrade.sql").write_text("someone's own dump")
    now = utcnow()

    paths = [
        back_up(f"sqlite:///{tmp_path / 'test.db'}", folder, keep=2, now=now + timedelta(days=day))
        for day in range(3)
    ]

    assert sorted(p.name for p in folder.iterdir()) == sorted(
        ["before-upgrade.sql", paths[1].name, paths[2].name]
    )
    with sqlite3.connect(paths[2]) as copy:
        assert copy.execute("SELECT name FROM products").fetchall() == [("Laptop",)]


def test_a_missing_sqlite_file_is_not_backed_up_as_an_empty_one(tmp_path) -> None:
    with pytest.raises(BackupError, match="does not exist"):
        back_up(f"sqlite:///{tmp_path / 'gone.db'}", tmp_path / "b", keep=3, now=utcnow())
    assert list((tmp_path / "b").iterdir()) == []


def test_postgres_without_pg_dump_says_what_to_install(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(backups.shutil, "which", lambda _name: None)

    with pytest.raises(BackupError, match="pg_dump is not installed"):
        back_up("postgresql+psycopg://pm:secret@db/pm", tmp_path, keep=3, now=utcnow())


def test_pg_dump_gets_the_password_out_of_sight(tmp_path, monkeypatch) -> None:
    calls = []

    def fake_run(args, *, env, **_options):
        calls.append((args, env))
        target = next(arg for arg in args if arg.startswith("--file="))
        Path(target.removeprefix("--file=")).write_bytes(b"PGDMP")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(backups.shutil, "which", lambda _name: "/usr/bin/pg_dump")
    monkeypatch.setattr(backups.subprocess, "run", fake_run)

    path = back_up("postgresql+psycopg://pm:secret@db:5433/prices", tmp_path, keep=3, now=utcnow())

    [(args, env)] = calls
    assert "--dbname=host='db' port='5433' user='pm' dbname='prices'" in args
    assert not any("secret" in arg for arg in args)
    assert env["PGPASSWORD"] == "secret"
    assert path.suffix == ".dump" and path.read_bytes() == b"PGDMP"


def test_backups_named_before_0_9_still_count_as_old_ones(session_factory, tmp_path) -> None:
    folder = tmp_path / "backups"
    folder.mkdir()
    (folder / "price_monitor-20200101-000000.db").write_bytes(b"old")
    (folder / "price_monitor-20200102-000000.db").write_bytes(b"newer")
    with session_factory.begin() as session:
        ProductRepository(session).add(name="Laptop", url="https://store.example/p/1")

    made = back_up(f"sqlite:///{tmp_path / 'test.db'}", folder, keep=2, now=utcnow())

    assert made.name.startswith("price-monitor-")
    assert sorted(path.name for path in folder.iterdir()) == sorted(
        ["price_monitor-20200102-000000.db", made.name]
    )


def test_pg_dump_keeps_the_urls_connection_options(tmp_path, monkeypatch) -> None:
    calls = []

    def fake_run(args, **_options):
        calls.append(args)
        target = next(arg for arg in args if arg.startswith("--file="))
        Path(target.removeprefix("--file=")).write_bytes(b"PGDMP")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(backups.shutil, "which", lambda _name: "/usr/bin/pg_dump")
    monkeypatch.setattr(backups.subprocess, "run", fake_run)

    back_up(
        "postgresql+psycopg://pm@/prices?host=/var/run/postgresql&sslmode=require&password=x",
        tmp_path,
        keep=3,
        now=utcnow(),
    )

    [args] = calls
    assert "--dbname=host='/var/run/postgresql' user='pm' dbname='prices' sslmode='require'" in args


def test_a_failed_pg_dump_leaves_no_half_backup(tmp_path, monkeypatch) -> None:
    def fake_run(args, **_options):
        target = next(arg for arg in args if arg.startswith("--file="))
        Path(target.removeprefix("--file=")).write_bytes(b"PGD")
        return subprocess.CompletedProcess(args, 1, "", "connection refused")

    monkeypatch.setattr(backups.shutil, "which", lambda _name: "/usr/bin/pg_dump")
    monkeypatch.setattr(backups.subprocess, "run", fake_run)

    with pytest.raises(BackupError, match="connection refused"):
        back_up("postgresql+psycopg://pm@db/pm", tmp_path, keep=3, now=utcnow())
    assert list(tmp_path.iterdir()) == []


def test_backups_another_process_makes_are_watched_too(session_factory, tmp_path) -> None:
    # Docker Compose: the app makes no backups (empty folder); its `backup` service marks them.
    settings = settings_for(tmp_path, backup_dir="")
    now = utcnow()
    with session_factory.begin() as session:
        StatusRepository(session).set(BACKUP, now - timedelta(days=1))
    assert not monitor_health(session_factory, settings, now=now).backup_overdue

    # Three days without a new one: the backup service stopped.
    health = monitor_health(session_factory, settings, now=now + timedelta(days=2))
    assert health.backup_overdue and health.last_backup == now - timedelta(days=1)


def test_one_product_failing_to_compact_costs_neither_the_others_nor_the_backup(
    session_factory, tmp_path, monkeypatch
) -> None:
    now = utcnow()
    with session_factory.begin() as session:
        repository = ProductRepository(session)
        for number in (1, 2):
            product = repository.add(name="Laptop", url=f"https://store.example/p/{number}")
            for days in (200, 199, 198):  # the same price: the last two are repeats
                repository.record_observation(
                    product,
                    price=Decimal("100"),
                    currency="MXN",
                    source="json-ld",
                    observed_at=now - timedelta(days=days),
                )
    compact = ProductRepository.compact_history

    def locked_for_the_first(self, *, product_id, **options):
        if product_id == 1:
            raise RuntimeError("database is locked")
        return compact(self, product_id=product_id, **options)

    monkeypatch.setattr(ProductRepository, "compact_history", locked_for_the_first)

    report = run_maintenance_if_due(session_factory, settings_for(tmp_path), now=now)

    assert report is not None and report.compacted == 2  # product 2's repeats
    assert report.backup is not None and report.backup.is_file()
    with session_factory() as session:
        repository = ProductRepository(session)
        assert len(repository.history(1, limit=10)) == 3
        assert len(repository.history(2, limit=10)) == 1


def test_a_password_in_the_urls_query_also_goes_to_pg_dump_out_of_sight(
    tmp_path, monkeypatch
) -> None:
    calls = []

    def fake_run(args, *, env, **_options):
        calls.append((args, env))
        target = next(arg for arg in args if arg.startswith("--file="))
        Path(target.removeprefix("--file=")).write_bytes(b"PGDMP")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(backups.shutil, "which", lambda _name: "/usr/bin/pg_dump")
    monkeypatch.setattr(backups.subprocess, "run", fake_run)

    back_up(
        "postgresql+psycopg://pm@db/prices?password=s3cret&sslmode=require",
        tmp_path,
        keep=3,
        now=utcnow(),
    )

    [(args, env)] = calls
    assert env["PGPASSWORD"] == "s3cret"
    assert not any("s3cret" in arg for arg in args)
    [dbname] = [arg for arg in args if arg.startswith("--dbname=")]
    assert "password" not in dbname
