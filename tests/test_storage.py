"""SQLite storage (stage B): schema, spending, fail-fast, rollback, retries, error mapping."""

import logging
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fintrack.api.app import create_app
from fintrack.domain.errors import ConflictError, StorageUnavailableError, ValidationError
from fintrack.domain.models import IdempotencyRecord
from fintrack.domain.services import (
    AccountService,
    BudgetService,
    CategoryService,
    NewTransaction,
    TransactionService,
)
from fintrack.main import STORAGE_LOGGER, build_database
from fintrack.storage.maintenance import create_indexes
from fintrack.storage.sqlite import (
    SqliteDatabase,
    SqliteIdempotencyStore,
    StorageStartupError,
    _month_range,
)
from fintrack_store import RetryPolicy, SqliteConnector, Store
from tests.conftest import LogLines

DAY = date(2026, 12, 8)


@pytest.fixture
def db(tmp_path: Path) -> SqliteDatabase:
    # busy_timeout=0: a held lock fails at once, so the retry tests do not wait.
    path = str(tmp_path / "fintrack.db")
    return build_database(path, busy_timeout=0, retry=RetryPolicy(delays=(0, 0, 0)))


def _attached(path: str, retry: RetryPolicy) -> SqliteDatabase:
    """The same file with other injected dependencies, without the startup step (which would
    itself wait for a held lock): what DI makes possible."""
    connector = SqliteConnector(path, busy_timeout=0)
    store = Store(
        connector, retry=retry, clock=time.perf_counter, logger=logging.getLogger(STORAGE_LOGGER)
    )
    return SqliteDatabase(store, connector)


@pytest.fixture
def locked(db: SqliteDatabase) -> Iterator[sqlite3.Connection]:
    """Another writer holding the write lock, as a concurrent process would."""
    other = sqlite3.connect(db.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    yield other
    other.rollback()
    other.close()


def _seed(db: SqliteDatabase) -> NewTransaction:
    account = AccountService(db.unit_of_work, "alice").create("Main", "UAH")
    category = CategoryService(db.unit_of_work, "alice").create("Food")
    return NewTransaction(account.id, category.id, Decimal("10.10"), DAY)


def test_startup_configures_wal_fk_and_schema(db: SqliteDatabase) -> None:
    conn = db.connect()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    assert {"account", "category", "transaction", "budget", "idempotency_key"} <= tables
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.ping()


def test_startup_fails_fast_on_bad_path(tmp_path: Path) -> None:
    with pytest.raises(StorageStartupError):
        build_database(str(tmp_path / "missing-dir" / "x.db"))


def test_app_process_exits_when_db_unavailable(tmp_path: Path) -> None:
    env = {**os.environ, "FINTRACK_DB_PATH": str(tmp_path / "missing-dir" / "x.db")}

    proc = subprocess.run(
        [sys.executable, "-c", "from fintrack.main import app"],
        env=env,
        capture_output=True,
        text=True,
    )

    assert proc.returncode != 0
    assert "StorageStartupError" in proc.stderr


def test_importing_main_has_no_side_effects(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "FINTRACK_DB_PATH"}

    proc = subprocess.run(
        [sys.executable, "-c", "import fintrack.main"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert list(tmp_path.iterdir()) == []  # no fintrack.db, -wal or -shm in the CWD
    assert proc.stdout == proc.stderr == ""  # no logging configured either


def test_lazy_app_opens_db_from_env(tmp_path: Path) -> None:
    env = {**os.environ, "FINTRACK_DB_PATH": str(tmp_path / "lazy.db")}

    proc = subprocess.run(
        [sys.executable, "-c", "from fintrack.main import app; print(app.title)"],
        env=env,
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[-1] == "FinTrack"
    assert (tmp_path / "lazy.db").exists()


def test_total_spent_by_month_and_currency(db: SqliteDatabase) -> None:
    command = _seed(db)
    usd = AccountService(db.unit_of_work, "alice").create("Travel", "USD")
    service = TransactionService(db.unit_of_work, "alice")
    for key, account, amount, day in [
        ("a", command.account_id, "10.10", DAY),
        ("b", command.account_id, "0.20", date(2026, 12, 31)),
        ("c", command.account_id, "99", date(2026, 11, 30)),
        ("d", usd.id, "7", DAY),
    ]:
        service.create(NewTransaction(account, command.category_id, Decimal(amount), day), key)

    with db.unit_of_work() as uow:
        assert uow.transactions.total_spent(command.category_id, "2026-12", "UAH") == Decimal(
            "10.30"
        )
        assert uow.transactions.total_spent(command.category_id, "2026-12", "USD") == Decimal(7)


def test_failed_unit_of_work_rolls_back_transaction_and_key(
    db: SqliteDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = _seed(db)

    def broken_save(self: SqliteIdempotencyStore, record: IdempotencyRecord) -> None:
        raise RuntimeError("crash between the two inserts")

    monkeypatch.setattr(SqliteIdempotencyStore, "save", broken_save)
    with pytest.raises(RuntimeError):
        TransactionService(db.unit_of_work, "alice").create(command, "key")
    monkeypatch.undo()

    conn = db.connect()
    assert conn.execute('SELECT count(*) FROM "transaction"').fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM idempotency_key").fetchone()[0] == 0


def test_idempotent_replay_survives_reconnect(db: SqliteDatabase) -> None:
    command = _seed(db)
    first = TransactionService(db.unit_of_work, "alice").create(command, "key")

    reopened = build_database(db.path)
    replay = TransactionService(reopened.unit_of_work, "alice").create(command, "key")

    assert replay == first


def test_unique_violation_maps_to_conflict(db: SqliteDatabase) -> None:
    with db.unit_of_work() as uow:
        uow.categories.add("alice", "Food")
        with pytest.raises(ConflictError):
            uow.categories.add("alice", "Food")


def test_foreign_key_violation_maps_to_validation(db: SqliteDatabase) -> None:
    with pytest.raises(ValidationError), db.unit_of_work() as uow:
        uow.transactions.add(404, 404, Decimal(1), DAY, "")


def test_locked_db_retries_then_unavailable(
    db: SqliteDatabase, locked: sqlite3.Connection, log_lines: LogLines
) -> None:
    sleeps: list[float] = []
    db = _attached(db.path, RetryPolicy(delays=(0.05, 0.1, 0.2), sleep=sleeps.append))

    with pytest.raises(StorageUnavailableError), db.unit_of_work():
        pass

    assert sleeps == [0.05, 0.1, 0.2]
    retries = [line for line in log_lines() if line["msg"] == "db busy, retrying"]
    assert [line["attempt"] for line in retries] == [1, 2, 3]


def test_retry_succeeds_when_lock_released(db: SqliteDatabase, locked: sqlite3.Connection) -> None:
    db = _attached(db.path, RetryPolicy(delays=(0, 0, 0), sleep=lambda _: locked.rollback()))

    with db.unit_of_work() as uow:
        assert uow.accounts.list_by_owner("alice") == []


def test_api_returns_503_with_retry_after_and_logs_bp_id(
    db: SqliteDatabase, locked: sqlite3.Connection, log_lines: LogLines
) -> None:
    client = TestClient(create_app(health_probe=db, uow_factory=db.unit_of_work))

    response = client.post(
        "/accounts",
        json={"name": "Main", "currency": "UAH"},
        headers={"X-Actor-Id": "alice", "X-Business-Process-Id": "bp-503"},
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert response.json()["error"] == {
        "code": "storage_unavailable",
        "message": "Storage is temporarily unavailable",
        "bp_id": "bp-503",
    }
    db_lines = [line for line in log_lines() if line["logger"] == "fintrack.storage.sqlite"]
    assert len([line for line in db_lines if line["msg"] == "db busy, retrying"]) == 3
    assert {line["bp_id"] for line in db_lines} == {"bp-503"}


def test_reads_are_served_while_another_writer_holds_the_lock(
    db: SqliteDatabase, locked: sqlite3.Connection
) -> None:
    """ADR-0007: read-only units of work use BEGIN DEFERRED, so a held write lock (the
    baseline's main wait) does not delay or fail GET requests."""
    client = TestClient(create_app(health_probe=db, uow_factory=db.unit_of_work))
    headers = {"X-Actor-Id": "alice"}

    reads = [client.get(url, headers=headers) for url in ("/accounts", "/transactions")]
    write = client.post("/accounts", json={"name": "Main", "currency": "UAH"}, headers=headers)

    assert [r.status_code for r in reads] == [200, 200]
    assert write.status_code == 503


def test_db_operations_logged_with_bp_id(db: SqliteDatabase, log_lines: LogLines) -> None:
    client = TestClient(create_app(health_probe=db, uow_factory=db.unit_of_work))

    client.post(
        "/accounts",
        json={"name": "Main", "currency": "UAH"},
        headers={"X-Actor-Id": "alice", "X-Business-Process-Id": "bp-db"},
    )

    ops = [
        (line["op"], line["rows"], line["bp_id"]) for line in log_lines() if line["msg"] == "db op"
    ]
    assert ops == [("begin", 0, "bp-db"), ("accounts.add", 1, "bp-db"), ("commit", 0, "bp-db")]


def test_health_reports_unavailable_db(tmp_path: Path) -> None:
    assert not _attached(str(tmp_path / "missing-dir" / "x.db"), RetryPolicy()).ping()


def test_db_file_lost_at_runtime_gives_503_and_is_not_recreated(db: SqliteDatabase) -> None:
    client = TestClient(create_app(health_probe=db, uow_factory=db.unit_of_work))
    headers = {"X-Actor-Id": "alice"}
    assert client.post("/accounts", json={"name": "A", "currency": "UAH"}, headers=headers)
    for suffix in ("", "-wal", "-shm"):
        Path(db.path + suffix).unlink(missing_ok=True)

    health = client.get("/health")
    response = client.post("/accounts", json={"name": "B", "currency": "UAH"}, headers=headers)

    assert health.status_code == 503
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert not Path(db.path).exists()  # no silent empty database


def test_spent_query_uses_category_date_index_range(db: SqliteDatabase) -> None:
    create_indexes(db)  # a separate step (python -m fintrack.ops indexes), not startup
    conn = db.connect()
    plan = " ".join(
        row[3]
        for row in conn.execute(
            'EXPLAIN QUERY PLAN SELECT t.amount FROM "transaction" AS t '
            "JOIN account AS a ON a.id = t.account_id "
            "WHERE t.category_id = ? AND t.date >= ? AND t.date < ? AND a.currency = ?",
            (1, *_month_range("2026-12"), "UAH"),
        )
    )

    assert "transaction_category_date (category_id=? AND date>? AND date<?)" in plan


@pytest.mark.parametrize(
    ("month", "expected"),
    [("2026-01", ("2026-01-01", "2026-02-01")), ("2026-12", ("2026-12-01", "2027-01-01"))],
)
def test_month_range_is_half_open(month: str, expected: tuple[str, str]) -> None:
    assert _month_range(month) == expected


@pytest.mark.parametrize("url", ["/accounts", "/categories", "/transactions", "/budgets"])
def test_list_endpoints_have_no_n_plus_1(db: SqliteDatabase, url: str) -> None:
    """The SQL statement count of a list request does not grow with the number of rows."""
    statements: list[str] = []
    connector = SqliteConnector(db.path)

    def traced() -> sqlite3.Connection:  # an injected connection factory that traces SQL
        conn = connector()
        conn.set_trace_callback(statements.append)
        return conn

    traced_db = build_database(db.path, connect=traced)
    client = TestClient(create_app(health_probe=traced_db, uow_factory=traced_db.unit_of_work))

    def seed_and_count(n: int) -> int:
        for i in range(n):
            command = _seed_named(db, f"{n}-{i}")
            TransactionService(db.unit_of_work, "alice").create(command, f"{n}-{i}")
            BudgetService(db.unit_of_work, "alice").set(
                command.category_id, f"2026-{i % 12 + 1:02d}", Decimal(50), "UAH"
            )
        statements.clear()
        response = client.get(url, headers={"X-Actor-Id": "alice"})
        assert response.status_code == 200
        return len(statements)

    one = seed_and_count(1)
    many = seed_and_count(10)

    assert len(client.get(url, headers={"X-Actor-Id": "alice"}).json()) == 11
    assert many == one, statements


def _seed_named(db: SqliteDatabase, suffix: str) -> NewTransaction:
    account = AccountService(db.unit_of_work, "alice").create(f"Main {suffix}", "UAH")
    category = CategoryService(db.unit_of_work, "alice").create(f"Food {suffix}")
    return NewTransaction(account.id, category.id, Decimal("1"), DAY)
