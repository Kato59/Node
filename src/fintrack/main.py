"""Composition root: wires storage implementations into the API.

This is the only module allowed to import both ``fintrack.api`` and ``fintrack.storage``, and
the only one that builds ``fintrack_store`` objects (ADR-0007): the connection factory, the
retry policy, the clock and the logger are chosen here and injected through constructors.
Run with: ``uvicorn fintrack.main:app --reload``.

Stage B (spec.md): SQLite backs every port. Importing this module has no side effects:
the database is opened and verified with ``SELECT 1`` only when ``app`` is first accessed
(``build_app``), which is what uvicorn does at startup — so a broken ``FINTRACK_DB_PATH``
still stops the process at startup, but ``import fintrack.main`` never creates a DB file.
"""

import logging
import os
import time
from pathlib import Path

from fastapi import FastAPI

from fintrack.api.app import create_app
from fintrack.logs import configure_logging
from fintrack.storage.sqlite import MIGRATIONS_DIR, SqliteDatabase
from fintrack_store import ConnectionFactory, RetryPolicy, SqliteConnector, Store

DB_PATH_ENV = "FINTRACK_DB_PATH"
DEFAULT_DB_PATH = "fintrack.db"
STORAGE_LOGGER = "fintrack.storage.sqlite"  # bp_id/actor_id come from the fintrack log filter
BUSY_TIMEOUT_S = 0.5

_app: FastAPI | None = None


def build_database(
    path: str,
    *,
    busy_timeout: float = BUSY_TIMEOUT_S,
    retry: RetryPolicy | None = None,
    connect: ConnectionFactory | None = None,
    migrations_dir: Path = MIGRATIONS_DIR,
) -> SqliteDatabase:
    """Assemble ``fintrack_store`` for ``path`` and open the database (migrations; fail-fast).

    ``connect`` replaces the runtime connection factory (tests trace SQL with it); startup
    still bootstraps the file through ``SqliteConnector``.
    """
    connector = SqliteConnector(path, busy_timeout=busy_timeout)
    store = Store(
        connect or connector,
        retry=retry or RetryPolicy(),
        clock=time.perf_counter,
        logger=logging.getLogger(STORAGE_LOGGER),
    )
    return SqliteDatabase.open(store, connector, migrations_dir=migrations_dir)


def build_app(db_path: str | None = None) -> FastAPI:
    """Open the database (fail-fast) and build the ASGI app around it."""
    configure_logging()
    db = build_database(db_path or os.environ.get(DB_PATH_ENV, DEFAULT_DB_PATH))
    return create_app(health_probe=db, uow_factory=db.unit_of_work)


def __getattr__(name: str) -> FastAPI:
    """Lazy ``fintrack.main:app`` (PEP 562): built once, on first access."""
    global _app
    if name != "app":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if _app is None:
        _app = build_app()
    return _app
