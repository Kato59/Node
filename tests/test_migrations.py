"""Numbered DDL migrations at startup and the out-of-band steps of ``python -m fintrack.ops``.

spec.md, «Міграції без простою»: only DDL runs in ``SqliteDatabase.open`` (before ``/health``
can be 200); indexes, data migrations and seed are separate, idempotent commands.
"""

import sqlite3
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from fintrack import ops
from fintrack.domain.services import (
    AccountService,
    BudgetService,
    CategoryService,
    NewTransaction,
    TransactionService,
)
from fintrack.storage.maintenance import apply_data_migrations, create_indexes, seed
from fintrack.storage.sqlite import (
    MIGRATIONS_DIR,
    SqliteDatabase,
    StorageStartupError,
    load_migrations,
    split_statements,
)
from tests.conftest import LogLines

INDEXES = {"account_owner", "transaction_category_date"}
TABLES = {"account", "category", "transaction", "budget", "idempotency_key"}

# The pre-migrations SCHEMA script (tables + indexes, no schema_migrations), as databases
# created by earlier versions of FinTrack look on disk.
LEGACY_SCHEMA = """
CREATE TABLE account (id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3));
CREATE INDEX account_owner ON account (owner_id);
CREATE TABLE category (id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL,
    UNIQUE (owner_id, name));
CREATE TABLE "transaction" (id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES account (id),
    category_id INTEGER NOT NULL REFERENCES category (id),
    amount TEXT NOT NULL, date TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE INDEX transaction_category_date ON "transaction" (category_id, date);
CREATE TABLE budget (id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES category (id),
    month TEXT NOT NULL, limit_amount TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3), UNIQUE (category_id, month));
CREATE TABLE idempotency_key (actor_id TEXT NOT NULL, key TEXT NOT NULL,
    request_hash TEXT NOT NULL, response_body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (actor_id, key));
INSERT INTO account (owner_id, name, currency) VALUES ('alice', 'Old', 'UAH');
"""


def _names(path: Path, kind: str) -> set[str]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite_%'", (kind,)
        )
        return {row[0] for row in rows}


def _rows(path: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(path)
    try:
        return [tuple(row) for row in conn.execute(sql)]
    finally:
        conn.close()


def _write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(exist_ok=True)
    for name, sql in files.items():
        (directory / name).write_text(sql, encoding="utf-8")
    return directory


# --- startup: DDL migrations only -------------------------------------------------
def test_startup_applies_ddl_only_and_records_version(tmp_path: Path) -> None:
    path = tmp_path / "fintrack.db"

    SqliteDatabase.open(str(path))

    assert TABLES | {"schema_migrations"} <= _names(path, "table")
    assert "data_migrations" not in _names(path, "table")  # data step did not run
    assert not INDEXES & _names(path, "index")  # indexes are not built at startup
    assert _rows(path, "SELECT version FROM schema_migrations") == [("0001",)]
    assert _rows(path, "SELECT count(*) FROM account") == [(0,)]  # no seed at startup


def test_restart_is_idempotent(tmp_path: Path, log_lines: LogLines) -> None:
    path = tmp_path / "fintrack.db"
    SqliteDatabase.open(str(path))
    first = _rows(path, "SELECT version, applied_at FROM schema_migrations")

    SqliteDatabase.open(str(path))

    assert _rows(path, "SELECT version, applied_at FROM schema_migrations") == first
    ready = [line for line in log_lines() if line["msg"] == "db ready"]
    assert [line["migrations_applied"] for line in ready] == [["0001"], []]


def test_migrations_apply_in_version_order_and_only_new_ones(tmp_path: Path) -> None:
    migrations = _write(
        tmp_path / "m",
        {
            # 0002 depends on 0001; written first so directory order != version order.
            "0002_add_column.sql": "ALTER TABLE thing ADD COLUMN label TEXT;",
            "0001_create.sql": "CREATE TABLE thing (id INTEGER PRIMARY KEY);",
            "indexes.sql": "CREATE INDEX nope ON missing (x);",  # not a DDL migration: ignored
        },
    )
    path = tmp_path / "fintrack.db"
    SqliteDatabase.open(str(path), migrations_dir=migrations)

    _write(migrations, {"0003_add_index_free_table.sql": "CREATE TABLE other (id INTEGER);"})
    SqliteDatabase.open(str(path), migrations_dir=migrations)

    assert _rows(path, "SELECT version FROM schema_migrations ORDER BY applied_at, version") == [
        ("0001",),
        ("0002",),
        ("0003",),
    ]
    assert [row[1] for row in _rows(path, "PRAGMA table_info(thing)")] == ["id", "label"]


def test_failing_migration_rolls_back_and_stops_startup(tmp_path: Path) -> None:
    migrations = _write(
        tmp_path / "m",
        {
            "0001_ok.sql": "CREATE TABLE a (id INTEGER);",
            "0002_broken.sql": "CREATE TABLE b (id INTEGER);\nINSERT INTO missing VALUES (1);",
        },
    )
    path = tmp_path / "fintrack.db"

    with pytest.raises(StorageStartupError):
        SqliteDatabase.open(str(path), migrations_dir=migrations)

    assert _rows(path, "SELECT version FROM schema_migrations") == [("0001",)]
    assert "b" not in _names(path, "table")  # 0002 is all or nothing


@pytest.mark.parametrize(
    "files",
    [
        {"001_short.sql": "SELECT 1;"},
        {"0001_Upper.sql": "SELECT 1;"},
        {"0001_a.sql": "SELECT 1;", "0001_b.sql": "SELECT 2;"},
    ],
)
def test_bad_or_duplicate_migration_files_stop_startup(
    tmp_path: Path, files: dict[str, str]
) -> None:
    with pytest.raises(StorageStartupError):
        SqliteDatabase.open(str(tmp_path / "x.db"), migrations_dir=_write(tmp_path / "m", files))


def test_legacy_database_is_adopted_without_losing_data(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(LEGACY_SCHEMA)

    db = SqliteDatabase.open(str(path))

    assert _rows(path, "SELECT version FROM schema_migrations") == [("0001",)]
    assert [a.name for a in AccountService(db.unit_of_work, "alice").list_all()] == ["Old"]


def test_packaged_migrations_are_well_formed() -> None:
    assert [m.version for m in load_migrations(MIGRATIONS_DIR)] == ["0001"]
    assert [m.version for m in load_migrations(MIGRATIONS_DIR / "data")] == ["0001"]
    ddl = load_migrations(MIGRATIONS_DIR)[0].sql.upper()
    assert "CREATE INDEX" not in ddl
    assert "INSERT" not in ddl


def test_split_statements_respects_quotes_and_comments() -> None:
    sql = "-- a; comment\nINSERT INTO t VALUES ('x;y');\nSELECT 1; -- trailing\n-- end\n"

    assert split_statements(sql) == [
        "-- a; comment\nINSERT INTO t VALUES ('x;y');",
        "SELECT 1; -- trailing",
    ]
    with pytest.raises(StorageStartupError):
        split_statements("SELECT 1;\nSELECT 2")


# --- the app works without the separate steps -------------------------------------
def test_app_works_without_indexes(tmp_path: Path) -> None:
    db = SqliteDatabase.open(str(tmp_path / "fintrack.db"))
    account = AccountService(db.unit_of_work, "alice").create("Main", "UAH")
    category = CategoryService(db.unit_of_work, "alice").create("Food")
    BudgetService(db.unit_of_work, "alice").set(category.id, "2026-12", Decimal("100"), "UAH")
    command = NewTransaction(account.id, category.id, Decimal("120"), date(2026, 12, 8))

    result = TransactionService(db.unit_of_work, "alice").create(command, "k1")

    assert not INDEXES & _names(Path(db.path), "index")
    assert result.budget_status is not None
    assert result.budget_status.spent == Decimal("120")
    assert result.budget_status.over_budget


# --- python -m fintrack.ops -------------------------------------------------------
def test_ops_indexes_creates_indexes_idempotently(tmp_path: Path) -> None:
    path = tmp_path / "fintrack.db"

    assert ops.main(["indexes", "--db", str(path)]) == 0
    assert ops.main(["indexes", "--db", str(path)]) == 0

    assert _names(path, "index") >= INDEXES


def test_ops_data_applies_data_migrations_once(tmp_path: Path) -> None:
    path = tmp_path / "fintrack.db"
    db = SqliteDatabase.open(str(path))
    with sqlite3.connect(path) as conn:  # a row written past the domain validation
        conn.execute("INSERT INTO account (owner_id, name, currency) VALUES ('bob', 'B', 'usd')")

    assert ops.main(["data", "--db", str(path)]) == 0

    assert _rows(path, "SELECT currency FROM account") == [("USD",)]
    assert _rows(path, "SELECT version FROM data_migrations") == [("0001",)]
    assert apply_data_migrations(db) == []  # second run: nothing pending


def test_ops_seed_is_idempotent_and_never_runs_at_startup(tmp_path: Path) -> None:
    path = tmp_path / "fintrack.db"
    db = SqliteDatabase.open(str(path))
    assert AccountService(db.unit_of_work, "demo").list_all() == []

    assert ops.main(["seed", "--db", str(path)]) == 0
    seed(db)

    assert [a.name for a in AccountService(db.unit_of_work, "demo").list_all()] == ["Demo card"]
    assert [c.name for c in CategoryService(db.unit_of_work, "demo").list_all()] == ["Groceries"]
    assert len(TransactionService(db.unit_of_work, "demo").list_all()) == 1
    assert len(BudgetService(db.unit_of_work, "demo").list_all()) == 1


def test_ops_reads_db_path_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "env.db"
    monkeypatch.setenv("FINTRACK_DB_PATH", str(path))

    assert ops.main(["indexes"]) == 0

    assert _names(path, "index") >= INDEXES


def test_ops_fails_on_unusable_db(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert ops.main(["seed", "--db", str(tmp_path / "missing-dir" / "x.db")]) == 1
    assert "fintrack.ops:" in capsys.readouterr().err


def test_ops_runs_as_module(tmp_path: Path) -> None:
    path = tmp_path / "fintrack.db"

    done = subprocess.run(
        [sys.executable, "-m", "fintrack.ops", "indexes", "--db", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert _names(path, "index") >= INDEXES


def test_create_indexes_on_open_database(tmp_path: Path) -> None:
    db = SqliteDatabase.open(str(tmp_path / "fintrack.db"))

    create_indexes(db)

    assert _names(Path(db.path), "index") >= INDEXES
