"""Out-of-band database steps, never run at startup (spec.md, «Міграції без простою»).

Indexes, data migrations and seed are kept out of ``SqliteDatabase.open`` so that a slow index
build or a large ``UPDATE`` never delays container readiness, and demo data never lands in a
real database together with the schema. Run them with ``python -m fintrack.ops``.
"""

import logging

from fintrack.storage.sqlite import MIGRATIONS_DIR, MigrationTable, SqliteDatabase
from fintrack_store import apply_migrations, load_migrations, run_script

logger = logging.getLogger(__name__)

INDEXES_SQL = MIGRATIONS_DIR / "indexes.sql"
DATA_MIGRATIONS_DIR = MIGRATIONS_DIR / "data"
SEED_SQL = MIGRATIONS_DIR / "seed.sql"


def create_indexes(db: SqliteDatabase) -> None:
    """``CREATE INDEX IF NOT EXISTS`` for every index in ``indexes.sql`` (idempotent)."""
    _run_file(db, "indexes", INDEXES_SQL.read_text(encoding="utf-8"))


def apply_data_migrations(db: SqliteDatabase) -> list[str]:
    """Apply pending ``data/NNNN_*.sql`` migrations (tracked in ``data_migrations``)."""
    conn = db.connect()
    try:
        table: MigrationTable = "data_migrations"
        migrations = load_migrations(DATA_MIGRATIONS_DIR)
        applied = apply_migrations(conn, migrations, table, logger=logger)
    finally:
        conn.close()
    logger.info("ops done", extra={"step": "data", "migrations_applied": applied})
    return applied


def seed(db: SqliteDatabase) -> None:
    """Insert demo data for actor ``demo`` (idempotent: re-running adds nothing)."""
    _run_file(db, "seed", SEED_SQL.read_text(encoding="utf-8"))


def _run_file(db: SqliteDatabase, step: str, sql: str) -> None:
    conn = db.connect()
    try:
        run_script(conn, sql)
    finally:
        conn.close()
    logger.info("ops done", extra={"step": step})
