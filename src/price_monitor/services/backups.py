"""Database backups: SQLite is copied with its own online backup, PostgreSQL is dumped with
pg_dump. Each backup is written next to its final name and renamed when complete, so a backup
cut short never looks like a good one, and only the newest `keep` are kept."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import URL, make_url

logger = logging.getLogger(__name__)

PREFIX = "price-monitor-"
# Backups made before 0.9.0; still counted when old ones are deleted.
_OLD_PREFIX = "price_monitor-"
_PG_DUMP_TIMEOUT_SECONDS = 3600


class BackupError(Exception):
    pass


def back_up(database_url: str, directory: Path, *, keep: int, now: datetime) -> Path:
    """Writes a backup into `directory` and returns its path. Raises BackupError."""
    url = make_url(database_url)
    backend = url.get_backend_name()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    try:
        # The backups hold everyone's data: readable by their owner only (on POSIX systems).
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"Cannot create the backup folder {directory}: {exc}") from exc
    if backend == "sqlite":
        target = directory / f"{PREFIX}{stamp}.db"
        _copy_sqlite(url, target)
    elif backend == "postgresql":
        target = directory / f"{PREFIX}{stamp}.dump"
        _dump_postgres(url, target)
    else:
        raise BackupError(f"Backups of {backend} databases are not supported")
    with contextlib.suppress(OSError):
        target.chmod(0o600)
    _keep_newest(directory, keep)
    return target


def _copy_sqlite(url: URL, target: Path) -> None:
    database = url.database
    if not database or database == ":memory:":
        raise BackupError("An in-memory database has nothing to back up")
    if not Path(database).is_file():
        raise BackupError(f"The database file {database} does not exist")
    partial = _partial(target)
    try:
        # The online backup copies a consistent snapshot while the monitor keeps writing.
        with (
            contextlib.closing(sqlite3.connect(database)) as source,
            contextlib.closing(sqlite3.connect(partial)) as copy,
        ):
            source.backup(copy, pages=1000)  # in steps: writers can go on between them
        partial.replace(target)
    except (sqlite3.Error, OSError) as exc:
        partial.unlink(missing_ok=True)
        raise BackupError(f"Could not copy the database: {exc}") from exc


def _conninfo(url: URL) -> str:
    """The URL as a libpq connection string, query options (sslmode, a socket `host`...)
    included, so pg_dump connects exactly where the app does. The password is left out."""
    settings: dict[str, object] = {
        "host": url.host,
        "port": url.port,
        "user": url.username,
        "dbname": url.database,
    }
    for name, value in url.query.items():
        settings[name] = value if isinstance(value, str) else value[-1]
    return " ".join(
        f"{name}={_conninfo_value(str(value))}"
        for name, value in settings.items()
        if value is not None and value != "" and name != "password"
    )


def _conninfo_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _dump_postgres(url: URL, target: Path) -> None:
    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        raise BackupError(
            "pg_dump is not installed: install the PostgreSQL client tools (the same major "
            "version as the server or newer). With the database in Docker Compose, start its "
            "`backup` service (docker compose up -d backup) and leave PM_BACKUP_DIR empty."
        )
    partial = _partial(target)
    args = [
        pg_dump,
        "--format=custom",
        "--no-password",
        f"--file={partial}",
        f"--dbname={_conninfo(url)}",
    ]
    # The password goes in the environment: on the command line any local user could read it.
    environment = dict(os.environ)
    in_query = url.query.get("password")
    password = url.password or (in_query if isinstance(in_query, str) else None)
    if password:
        environment["PGPASSWORD"] = str(password)
    try:
        result = subprocess.run(  # noqa: S603
            args,
            env=environment,
            capture_output=True,
            text=True,
            timeout=_PG_DUMP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        partial.unlink(missing_ok=True)
        raise BackupError(f"pg_dump did not finish: {exc}") from exc
    if result.returncode != 0:
        partial.unlink(missing_ok=True)
        raise BackupError(f"pg_dump failed: {result.stderr.strip()[:300]}")
    partial.replace(target)


def _partial(target: Path) -> Path:
    return target.with_name(target.name + ".part")


def _keep_newest(directory: Path, keep: int) -> None:
    # The names hold the date and time after the prefix, so they sort oldest first.
    backups = sorted(
        (
            path
            for prefix in (PREFIX, _OLD_PREFIX)
            for path in directory.glob(f"{prefix}*")
            if path.suffix in (".db", ".dump") and path.is_file()
        ),
        key=lambda path: path.name.removeprefix(PREFIX).removeprefix(_OLD_PREFIX),
    )
    for old in backups[:-keep]:
        try:
            old.unlink(missing_ok=True)
        except OSError as exc:
            # The new backup was made; an old one that can't go yet is no reason to fail it.
            logger.warning("Could not delete the old backup %s: %s", old, exc)
