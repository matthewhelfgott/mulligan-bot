"""SQLite connection and migration runner."""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(\d{4})_.+\.sql$")
log = logging.getLogger(__name__)


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: we manage transactions explicitly via transaction().
    # timeout: a backup can be reading, and Discord wants an answer within 3 seconds.
    conn = sqlite3.connect(path, isolation_level=None, timeout=1)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA secure_delete=ON")  # overwrite what is deleted, so backups lack it too
    # FULL: a save is on disk before the bot posts about it, so a power cut cannot undo a
    # result already shown in Discord (measured under 5% slower on a Raspberry Pi 2).
    conn.execute("PRAGMA synchronous=FULL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Commit on success, roll back on error. State is written here before any Discord call.

    The caller always sees the real error, and a failed save never leaves the connection
    stuck: SQLite may already have rolled back by itself (disk full, I/O
    error), a failed COMMIT is rolled back here, and if even that ROLLBACK fails, the
    transaction left open is rolled back before the next save. Nothing in it was committed,
    so nothing is lost."""
    if conn.in_transaction:
        log.error("A failed save left a transaction open; rolling it back before this save")
        conn.execute("ROLLBACK")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        _rollback(conn)
        raise


def _rollback(conn: sqlite3.Connection) -> None:
    """Undo the open transaction, if any, without hiding the error being handled."""
    if conn.in_transaction:
        # The original error matters more; the next transaction() rolls back what's left.
        with suppress(sqlite3.Error):
            conn.execute("ROLLBACK")


def _migration_files(directory: Path) -> list[tuple[int, Path]]:
    found = []
    for p in directory.iterdir():
        m = _MIGRATION_NAME.match(p.name)
        if m:
            found.append((int(m.group(1)), p))
    found.sort()
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        raise RuntimeError("Duplicate migration version numbers")
    return found


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return row["v"] or 0


def migrate(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> int:
    """Apply pending numbered migrations in order, each in its own transaction."""
    version = current_version(conn)
    for number, path in _migration_files(directory):
        if number <= version:
            continue
        statements = path.read_text(encoding="utf-8")
        # Off, or rebuilding a table would delete every row that refers to it. SQLite ignores
        # this inside a transaction.
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            with transaction(conn):
                # executescript would COMMIT implicitly, so split into statements instead.
                for stmt in _split_statements(statements):
                    conn.execute(stmt)
                if conn.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError(f"{path.name} would leave rows that refer to nothing")
                conn.execute("INSERT INTO schema_version (version) VALUES (?)", (number,))
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
        version = number
    return version


def _split_statements(script: str) -> list[str]:
    statements = []
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                statements.append(buf.strip())
            buf = ""
    # Blank lines and `--` comments after the last statement are fine. A
    # trailing /* block */ comment is still refused: loudly, at start-up.
    leftover = [line for line in buf.splitlines() if line.strip() and not _is_comment(line)]
    if leftover:
        raise ValueError(f"Incomplete SQL statement: {buf.strip()[:60]!r}")
    return statements


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith("--")
