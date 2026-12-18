"""fintrack-store on its own: no FinTrack import, every dependency injected by the test."""

import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from fintrack_store import (
    IntegrityViolationError,
    RetryPolicy,
    SqliteConnector,
    Store,
    StoreStartupError,
    StoreUnavailableError,
    apply_migrations,
    load_migrations,
    run_script,
    split_statements,
)

SCHEMA = """
CREATE TABLE parent (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER NOT NULL REFERENCES parent (id));
"""


class _Clock:
    """Deterministic clock: every reading advances by 5 ms."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 0.005
        return self.now


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def messages(self) -> list[str]:
        return [r.getMessage() for r in self.records]


@pytest.fixture
def records() -> Iterator[_Records]:
    handler = _Records()
    logger = logging.getLogger("test.store")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    yield handler
    logger.removeHandler(handler)


@pytest.fixture
def connector(tmp_path: Path) -> SqliteConnector:
    connector = SqliteConnector(str(tmp_path / "s.db"), busy_timeout=0)
    conn = connector.bootstrap()
    conn.execute("PRAGMA journal_mode = WAL")
    run_script(conn, SCHEMA)
    conn.close()
    return connector


def _store(connector: SqliteConnector, **overrides: object) -> Store:
    deps: dict[str, object] = {
        "retry": RetryPolicy(delays=(0, 0, 0)),
        "clock": _Clock(),
        "logger": logging.getLogger("test.store"),
    }
    deps.update(overrides)
    return Store(connector, **deps)  # type: ignore[arg-type]


def _count(connector: SqliteConnector, table: str) -> int:
    conn = connector()
    try:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def test_commit_on_clean_exit_and_rollback_on_exception(connector: SqliteConnector) -> None:
    store = _store(connector)
    with store.transaction() as tx:
        tx.run("parent.add", "INSERT INTO parent (name) VALUES (?)", ("a",))

    def failing() -> None:
        with store.transaction() as tx:
            tx.run("parent.add", "INSERT INTO parent (name) VALUES (?)", ("b",))
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        failing()

    assert _count(connector, "parent") == 1


def test_injected_clock_and_logger_time_every_statement(
    connector: SqliteConnector, records: _Records
) -> None:
    with _store(connector).transaction() as tx:
        rows = tx.run("parent.list", "SELECT * FROM parent")

    ops = [(r.op, r.rows, r.duration_ms) for r in records.records if r.getMessage() == "db op"]  # type: ignore[attr-defined]
    assert rows == []
    assert ops == [("begin", 0, 5.0), ("parent.list", 0, 5.0), ("commit", 0, 5.0)]


def test_unique_and_foreign_key_violations_are_told_apart(connector: SqliteConnector) -> None:
    store = _store(connector)
    with store.transaction() as tx:
        tx.run("parent.add", "INSERT INTO parent (name) VALUES ('x')")
        with pytest.raises(IntegrityViolationError) as unique:
            tx.run("parent.add", "INSERT INTO parent (name) VALUES ('x')")
        with pytest.raises(IntegrityViolationError) as foreign:
            tx.run("child.add", "INSERT INTO child (parent_id) VALUES (404)")

    assert unique.value.unique is True
    assert foreign.value.unique is False


def test_held_lock_is_retried_with_injected_sleep_then_unavailable(
    connector: SqliteConnector, records: _Records
) -> None:
    other = sqlite3.connect(connector.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    sleeps: list[float] = []
    store = _store(connector, retry=RetryPolicy(delays=(0.1, 0.2), sleep=sleeps.append))
    try:
        with pytest.raises(StoreUnavailableError), store.transaction():
            pass
    finally:
        other.rollback()
        other.close()

    assert sleeps == [0.1, 0.2]
    assert records.messages().count("db busy, retrying") == 2
    assert "db unavailable" in records.messages()


def test_retry_succeeds_once_the_lock_is_released(connector: SqliteConnector) -> None:
    other = sqlite3.connect(connector.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    store = _store(connector, retry=RetryPolicy(delays=(0,), sleep=lambda _: other.rollback()))

    with store.transaction() as tx:
        assert tx.run("parent.list", "SELECT * FROM parent") == []
    other.close()


def test_runtime_connector_never_creates_the_file(tmp_path: Path) -> None:
    missing = SqliteConnector(str(tmp_path / "missing.db"))
    store = _store(missing)

    assert store.ping() is False
    with pytest.raises(StoreUnavailableError), store.transaction():
        pass
    assert not (tmp_path / "missing.db").exists()


def test_run_outside_a_transaction_is_an_error(connector: SqliteConnector) -> None:
    tx = _store(connector).transaction()

    with pytest.raises(RuntimeError, match="not active"):
        tx.run("parent.list", "SELECT * FROM parent")


def test_migrations_apply_once_in_order(tmp_path: Path, records: _Records) -> None:
    directory = tmp_path / "m"
    directory.mkdir()
    (directory / "0002_more.sql").write_text("ALTER TABLE t ADD COLUMN label TEXT;", "utf-8")
    (directory / "0001_init.sql").write_text("CREATE TABLE t (id INTEGER);", "utf-8")
    (directory / "seed.sql").write_text("INSERT INTO t VALUES (1);", "utf-8")  # not a migration
    conn = SqliteConnector(str(tmp_path / "m.db")).bootstrap()
    logger = logging.getLogger("test.store")

    first = apply_migrations(conn, load_migrations(directory), "schema_migrations", logger=logger)
    second = apply_migrations(conn, load_migrations(directory), "schema_migrations", logger=logger)

    assert (first, second) == (["0001", "0002"], [])
    assert records.messages().count("migration applied") == 2
    conn.close()


def test_malformed_scripts_are_startup_errors(tmp_path: Path) -> None:
    (tmp_path / "001_short.sql").write_text("SELECT 1;", "utf-8")

    with pytest.raises(StoreStartupError):
        load_migrations(tmp_path)
    with pytest.raises(StoreStartupError):
        split_statements("SELECT 1;\nSELECT 2")
    with pytest.raises(ValueError, match="table name"):
        apply_migrations(
            sqlite3.connect(":memory:"), [], "x; DROP", logger=logging.getLogger("test.store")
        )


def test_read_only_transaction_does_not_wait_for_a_writer(connector: SqliteConnector) -> None:
    store = _store(connector)
    with store.transaction() as tx:
        tx.run("parent.add", "INSERT INTO parent (name) VALUES ('committed')")
    writer = sqlite3.connect(connector.path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO parent (name) VALUES ('uncommitted')")
    try:
        with store.transaction(read_only=True) as tx:  # busy_timeout=0, no retries needed
            names = [row["name"] for row in tx.run("parent.list", "SELECT name FROM parent")]
        with pytest.raises(StoreUnavailableError), store.transaction():
            pass  # a writer still waits for the write lock
    finally:
        writer.rollback()
        writer.close()

    assert tx.read_only is True
    assert names == ["committed"]  # a consistent snapshot, no dirty read


def test_read_only_transaction_rejects_writes(connector: SqliteConnector) -> None:
    with (
        _store(connector).transaction(read_only=True) as tx,
        pytest.raises(StoreUnavailableError, match="readonly"),
    ):
        tx.run("parent.add", "INSERT INTO parent (name) VALUES ('x')")

    assert _count(connector, "parent") == 0
