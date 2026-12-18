"""Numbered SQL migrations (``NNNN_name.sql``) and all-or-nothing SQL scripts."""

import logging
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from fintrack_store._errors import StoreStartupError

_MIGRATION_FILE = re.compile(r"^(?P<version>\d{4})_[a-z0-9_]+\.sql$")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class Migration:
    version: str  # the 4-digit prefix of the file name, e.g. "0001"
    name: str  # file name, for logs
    sql: str


def load_migrations(directory: Path) -> list[Migration]:
    """``NNNN_name.sql`` files of ``directory``, ordered by version.

    Other files (``indexes.sql``, ``seed.sql``) are ignored, but a file that starts with a
    digit and does not match ``NNNN_[a-z0-9_]+.sql``, or a repeated version, is an error:
    a mistyped migration must stop startup, not be silently skipped.
    """
    found: dict[str, Migration] = {}
    for path in sorted(directory.glob("*.sql")):
        match = _MIGRATION_FILE.fullmatch(path.name)
        if match is None:
            if path.name[:1].isdigit():
                raise StoreStartupError(f"Bad migration file name: {path.name!r}")
            continue
        version = match["version"]
        if version in found:
            raise StoreStartupError(
                f"Duplicate migration version {version}: {found[version].name}, {path.name}"
            )
        found[version] = Migration(version, path.name, path.read_text(encoding="utf-8"))
    return [found[version] for version in sorted(found)]


def split_statements(sql: str) -> list[str]:
    """Split a script into statements (``sqlite3.complete_statement`` respects quotes)."""
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    leftover = [
        line for line in buffer.splitlines() if line.strip() and not line.strip().startswith("--")
    ]
    if leftover:
        raise StoreStartupError(f"Incomplete SQL statement: {' '.join(leftover)[:80]!r}")
    return statements


def run_script(conn: sqlite3.Connection, sql: str) -> None:
    """Run every statement of ``sql`` in one ``BEGIN IMMEDIATE`` transaction (all or nothing).

    Unlike ``executescript``, this never commits a transaction behind our back.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        for statement in split_statements(sql):
            conn.execute(statement)
        conn.execute("COMMIT")
    except BaseException:
        conn.rollback()
        raise


def apply_migrations(
    conn: sqlite3.Connection,
    migrations: Sequence[Migration],
    table: str,
    *,
    logger: logging.Logger,
) -> list[str]:
    """Apply the migrations not yet recorded in ``table``, in order; return their versions.

    Each migration and its bookkeeping row commit together (``BEGIN IMMEDIATE``), and the
    "already applied?" check runs under that write lock, so two processes starting at once
    apply each migration exactly once. A failing migration rolls back and is raised.
    """
    if not _IDENTIFIER.fullmatch(table):
        raise ValueError(f"Bad migration table name: {table!r}")
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {table} (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied: list[str] = []
    for migration in migrations:
        conn.execute("BEGIN IMMEDIATE")
        try:
            done = conn.execute(
                f"SELECT 1 FROM {table} WHERE version = ?", (migration.version,)
            ).fetchone()
            if done is None:
                for statement in split_statements(migration.sql):
                    conn.execute(statement)
                conn.execute(
                    f"INSERT INTO {table} (version, applied_at) "
                    "VALUES (?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                    (migration.version,),
                )
            conn.execute("COMMIT")
        except BaseException:
            conn.rollback()
            logger.critical("migration failed", extra={"table": table, "migration": migration.name})
            raise
        if done is None:
            applied.append(migration.version)
            logger.info("migration applied", extra={"table": table, "migration": migration.name})
    return applied
