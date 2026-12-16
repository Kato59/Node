"""SQLite storage (stage B): DDL migrations, unit of work, repositories, retries, error mapping.

All SQL and all DB transactions of FinTrack live here. One connection per unit of work
(``BEGIN IMMEDIATE`` … ``COMMIT``/``ROLLBACK``), WAL journal, ``foreign_keys = ON``.
Transient ``database is locked/busy`` errors are retried with backoff, then reported
as ``StorageUnavailableError`` (HTTP 503). Every statement is logged with its result;
``bp_id`` is added by the log filter.
"""

import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import TracebackType
from typing import Any, Literal

from fintrack.domain.errors import ConflictError, StorageUnavailableError, ValidationError
from fintrack.domain.models import (
    Account,
    Budget,
    BudgetStatus,
    Category,
    IdempotencyRecord,
    Transaction,
    TransactionResult,
)

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
_MIGRATION_FILE = re.compile(r"^(?P<version>\d{4})_[a-z0-9_]+\.sql$")
type MigrationTable = Literal["schema_migrations", "data_migrations"]

_TRANSIENT = ("locked", "busy")


class StorageStartupError(RuntimeError):
    """The database could not be opened or verified at startup (fail-fast)."""


# --- numbered migrations ---------------------------------------------------------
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
                raise StorageStartupError(f"Bad migration file name: {path.name!r}")
            continue
        version = match["version"]
        if version in found:
            raise StorageStartupError(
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
        raise StorageStartupError(f"Incomplete SQL statement: {' '.join(leftover)[:80]!r}")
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
    conn: sqlite3.Connection, migrations: Sequence[Migration], table: MigrationTable
) -> list[str]:
    """Apply the migrations not yet recorded in ``table``, in order; return their versions.

    Each migration and its bookkeeping row commit together (``BEGIN IMMEDIATE``), and the
    "already applied?" check runs under that write lock, so two processes starting at once
    apply each migration exactly once. A failing migration rolls back and is raised.
    """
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


@dataclass(frozen=True)
class RetryPolicy:
    """Backoff between attempts on transient errors: len(delays) retries after the first try."""

    delays: Sequence[float] = (0.05, 0.1, 0.2)
    sleep: Callable[[float], None] = field(default=time.sleep)


def _integrity_error(exc: sqlite3.IntegrityError) -> Exception:
    if "UNIQUE" in str(exc):
        return ConflictError("Resource already exists")
    return ValidationError("Data violates a storage constraint")


def _with_retries[T](op: str, action: Callable[[], T], policy: RetryPolicy) -> T:
    """Run ``action``; retry transient errors, map the rest to domain errors."""
    for attempt, delay in enumerate((*policy.delays, None), start=1):
        try:
            return action()
        except sqlite3.IntegrityError as exc:
            logger.warning("db integrity error", extra={"op": op, "error": str(exc)})
            raise _integrity_error(exc) from exc
        except sqlite3.OperationalError as exc:
            transient = any(word in str(exc).lower() for word in _TRANSIENT)
            if transient and delay is not None:
                logger.warning(
                    "db busy, retrying",
                    extra={"op": op, "attempt": attempt, "delay_ms": int(delay * 1000)},
                )
                policy.sleep(delay)
                continue
            logger.error("db unavailable", extra={"op": op, "attempt": attempt, "error": str(exc)})
            raise StorageUnavailableError("Storage is temporarily unavailable") from exc
        except sqlite3.Error as exc:
            logger.error("db error", extra={"op": op, "error": str(exc)})
            raise StorageUnavailableError("Storage is temporarily unavailable") from exc
    raise AssertionError("unreachable")


class _Session:
    """The connection of one unit of work; the only place statements are executed."""

    def __init__(self, policy: RetryPolicy) -> None:
        self.policy = policy
        self.conn: sqlite3.Connection | None = None

    def run(self, op: str, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        conn = self.conn
        if conn is None:
            raise RuntimeError("Unit of work is not active")
        started = time.perf_counter()
        rows = _with_retries(op, lambda: conn.execute(sql, params).fetchall(), self.policy)
        logger.debug(
            "db op",
            extra={
                "op": op,
                "rows": len(rows),
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
        return rows


# --- Row mapping --------------------------------------------------------------------------
def _account(row: sqlite3.Row) -> Account:
    return Account(row["id"], row["owner_id"], row["name"], row["currency"])


def _category(row: sqlite3.Row) -> Category:
    return Category(row["id"], row["owner_id"], row["name"])


def _transaction(row: sqlite3.Row) -> Transaction:
    return Transaction(
        row["id"],
        row["account_id"],
        row["category_id"],
        Decimal(row["amount"]),
        date.fromisoformat(row["date"]),
        row["note"],
    )


def _budget(row: sqlite3.Row) -> Budget:
    return Budget(
        row["id"], row["category_id"], row["month"], Decimal(row["limit_amount"]), row["currency"]
    )


def _month_range(month: str) -> tuple[str, str]:
    """``YYYY-MM`` → half-open ISO date range ``[first day, first day of next month)``.

    Lets ``(category_id, date)`` index ranges serve month filters (``substr(date, 1, 7)``
    would only use the ``category_id`` prefix and scan the category's whole history).
    """
    year, mon = int(month[:4]), int(month[5:7])
    nxt = (year + 1, 1) if mon == 12 else (year, mon + 1)
    return f"{month}-01", f"{nxt[0]:04d}-{nxt[1]:02d}-01"


def _dump_result(result: TransactionResult) -> str:
    tx, status = result.transaction, result.budget_status
    return json.dumps(
        {
            "transaction": {
                "id": tx.id,
                "account_id": tx.account_id,
                "category_id": tx.category_id,
                "amount": str(tx.amount),
                "date": tx.date.isoformat(),
                "note": tx.note,
            },
            "budget": None
            if status is None
            else {
                "id": status.budget.id,
                "category_id": status.budget.category_id,
                "month": status.budget.month,
                "limit_amount": str(status.budget.limit_amount),
                "currency": status.budget.currency,
            },
            "spent": None if status is None else str(status.spent),
        }
    )


def _load_result(text: str) -> TransactionResult:
    data = json.loads(text)
    t = data["transaction"]
    tx = Transaction(
        t["id"],
        t["account_id"],
        t["category_id"],
        Decimal(t["amount"]),
        date.fromisoformat(t["date"]),
        t["note"],
    )
    b = data["budget"]
    if b is None:
        return TransactionResult(tx, None)
    budget = Budget(
        b["id"], b["category_id"], b["month"], Decimal(b["limit_amount"]), b["currency"]
    )
    return TransactionResult(tx, BudgetStatus(budget, Decimal(data["spent"])))


# --- Repositories -------------------------------------------------------------------------
class SqliteAccountRepository:
    def __init__(self, session: _Session) -> None:
        self._s = session

    def add(self, owner_id: str, name: str, currency: str) -> Account:
        [row] = self._s.run(
            "accounts.add",
            "INSERT INTO account (owner_id, name, currency) VALUES (?, ?, ?) RETURNING *",
            (owner_id, name, currency),
        )
        return _account(row)

    def get(self, account_id: int) -> Account | None:
        rows = self._s.run("accounts.get", "SELECT * FROM account WHERE id = ?", (account_id,))
        return _account(rows[0]) if rows else None

    def list_by_owner(self, owner_id: str) -> list[Account]:
        rows = self._s.run(
            "accounts.list_by_owner",
            "SELECT * FROM account WHERE owner_id = ? ORDER BY id",
            (owner_id,),
        )
        return [_account(row) for row in rows]


class SqliteCategoryRepository:
    def __init__(self, session: _Session) -> None:
        self._s = session

    def add(self, owner_id: str, name: str) -> Category:
        [row] = self._s.run(
            "categories.add",
            "INSERT INTO category (owner_id, name) VALUES (?, ?) RETURNING *",
            (owner_id, name),
        )
        return _category(row)

    def get(self, category_id: int) -> Category | None:
        rows = self._s.run("categories.get", "SELECT * FROM category WHERE id = ?", (category_id,))
        return _category(rows[0]) if rows else None

    def find_by_name(self, owner_id: str, name: str) -> Category | None:
        rows = self._s.run(
            "categories.find_by_name",
            "SELECT * FROM category WHERE owner_id = ? AND name = ?",
            (owner_id, name),
        )
        return _category(rows[0]) if rows else None

    def list_by_owner(self, owner_id: str) -> list[Category]:
        rows = self._s.run(
            "categories.list_by_owner",
            "SELECT * FROM category WHERE owner_id = ? ORDER BY id",
            (owner_id,),
        )
        return [_category(row) for row in rows]


class SqliteTransactionRepository:
    def __init__(self, session: _Session) -> None:
        self._s = session

    def add(
        self, account_id: int, category_id: int, amount: Decimal, on: date, note: str
    ) -> Transaction:
        [row] = self._s.run(
            "transactions.add",
            'INSERT INTO "transaction" (account_id, category_id, amount, date, note) '
            "VALUES (?, ?, ?, ?, ?) RETURNING *",
            (account_id, category_id, str(amount), on.isoformat(), note),
        )
        return _transaction(row)

    def get(self, transaction_id: int) -> Transaction | None:
        rows = self._s.run(
            "transactions.get", 'SELECT * FROM "transaction" WHERE id = ?', (transaction_id,)
        )
        return _transaction(rows[0]) if rows else None

    def delete(self, transaction_id: int) -> None:
        self._s.run(
            "transactions.delete",
            'DELETE FROM "transaction" WHERE id = ? RETURNING id',
            (transaction_id,),
        )

    def list_by_owner(
        self,
        owner_id: str,
        account_id: int | None = None,
        category_id: int | None = None,
        month: str | None = None,
    ) -> list[Transaction]:
        start, end = _month_range(month) if month is not None else (None, None)
        rows = self._s.run(
            "transactions.list_by_owner",
            'SELECT t.* FROM "transaction" AS t JOIN account AS a ON a.id = t.account_id '
            "WHERE a.owner_id = ? "
            "AND (? IS NULL OR t.account_id = ?) "
            "AND (? IS NULL OR t.category_id = ?) "
            "AND (? IS NULL OR (t.date >= ? AND t.date < ?)) "
            "ORDER BY t.date, t.id",
            (owner_id, account_id, account_id, category_id, category_id, month, start, end),
        )
        return [_transaction(row) for row in rows]

    def total_spent(self, category_id: int, month: str, currency: str) -> Decimal:
        rows = self._s.run(
            "transactions.total_spent",
            'SELECT t.amount FROM "transaction" AS t '
            "JOIN account AS a ON a.id = t.account_id "
            "WHERE t.category_id = ? AND t.date >= ? AND t.date < ? AND a.currency = ?",
            (category_id, *_month_range(month), currency),
        )
        # Summed in Python: SQLite's SUM() would go through float.
        return sum((Decimal(row["amount"]) for row in rows), start=Decimal(0))


class SqliteBudgetRepository:
    def __init__(self, session: _Session) -> None:
        self._s = session

    def upsert(self, category_id: int, month: str, limit_amount: Decimal, currency: str) -> Budget:
        [row] = self._s.run(
            "budgets.upsert",
            "INSERT INTO budget (category_id, month, limit_amount, currency) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (category_id, month) DO UPDATE SET "
            "limit_amount = excluded.limit_amount, currency = excluded.currency RETURNING *",
            (category_id, month, str(limit_amount), currency),
        )
        return _budget(row)

    def get(self, category_id: int, month: str) -> Budget | None:
        rows = self._s.run(
            "budgets.get",
            "SELECT * FROM budget WHERE category_id = ? AND month = ?",
            (category_id, month),
        )
        return _budget(rows[0]) if rows else None

    def list_by_owner(self, owner_id: str, month: str | None = None) -> list[Budget]:
        rows = self._s.run(
            "budgets.list_by_owner",
            "SELECT b.* FROM budget AS b JOIN category AS c ON c.id = b.category_id "
            "WHERE c.owner_id = ? AND (? IS NULL OR b.month = ?) ORDER BY b.month, b.category_id",
            (owner_id, month, month),
        )
        return [_budget(row) for row in rows]


class SqliteIdempotencyStore:
    def __init__(self, session: _Session) -> None:
        self._s = session

    def get(self, actor_id: str, key: str) -> IdempotencyRecord | None:
        rows = self._s.run(
            "idempotency.get",
            "SELECT * FROM idempotency_key WHERE actor_id = ? AND key = ?",
            (actor_id, key),
        )
        if not rows:
            return None
        row = rows[0]
        return IdempotencyRecord(
            actor_id, key, row["request_hash"], _load_result(row["response_body"])
        )

    def save(self, record: IdempotencyRecord) -> None:
        self._s.run(
            "idempotency.save",
            "INSERT INTO idempotency_key (actor_id, key, request_hash, response_body) "
            "VALUES (?, ?, ?, ?) RETURNING key",
            (record.actor_id, record.key, record.request_hash, _dump_result(record.result)),
        )


# --- Unit of work & database --------------------------------------------------------------
class SqliteUnitOfWork:
    """Implements ``fintrack.domain.ports.UnitOfWork`` with ``BEGIN IMMEDIATE``."""

    def __init__(self, db: "SqliteDatabase") -> None:
        self._db = db
        self._session = _Session(db.retry)
        self.accounts = SqliteAccountRepository(self._session)
        self.categories = SqliteCategoryRepository(self._session)
        self.transactions = SqliteTransactionRepository(self._session)
        self.budgets = SqliteBudgetRepository(self._session)
        self.idempotency = SqliteIdempotencyStore(self._session)

    def __enter__(self) -> "SqliteUnitOfWork":
        conn = _with_retries("connect", self._db.connect, self._db.retry)
        self._session.conn = conn
        try:
            # Takes the write lock up front: concurrent writers wait/retry here, not mid-way.
            self._session.run("begin", "BEGIN IMMEDIATE")
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None:
                self._session.run("commit", "COMMIT")
            else:
                self._rollback(exc_type.__name__)
        except BaseException:
            self._rollback("commit failed")
            raise
        finally:
            self._close()

    def _rollback(self, reason: str) -> None:
        conn = self._session.conn
        if conn is None or not conn.in_transaction:
            return
        try:
            conn.rollback()
            logger.info("db rollback", extra={"reason": reason})
        except sqlite3.Error:  # closing the connection discards the transaction anyway
            logger.exception("db rollback failed", extra={"reason": reason})

    def _close(self) -> None:
        if self._session.conn is not None:
            self._session.conn.close()
            self._session.conn = None


class SqliteDatabase:
    """Database resource: create with ``open`` at startup; also a ``HealthProbe``."""

    def __init__(
        self, path: str, *, busy_timeout: float = 0.5, retry: RetryPolicy | None = None
    ) -> None:
        self.path = path
        self.busy_timeout = busy_timeout
        self.retry = retry or RetryPolicy()

    @classmethod
    def open(
        cls,
        path: str,
        *,
        busy_timeout: float = 0.5,
        retry: RetryPolicy | None = None,
        migrations_dir: Path = MIGRATIONS_DIR,
    ) -> "SqliteDatabase":
        """Open, configure, migrate and verify the database (startup; fail-fast).

        Applies only the DDL migrations (``NNNN_*.sql``) before the app serves traffic —
        ``/health`` cannot be 200 until this returns. Indexes, data migrations and seed are
        separate steps (``python -m fintrack.ops``). Raises ``StorageStartupError``.
        """
        db = cls(path, busy_timeout=busy_timeout, retry=retry)
        migrations = load_migrations(migrations_dir)
        try:
            conn = db.connect(create=True)
            try:
                journal = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                applied = apply_migrations(conn, migrations, "schema_migrations")
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            logger.critical("db startup failed", extra={"path": path, "error": str(exc)})
            raise StorageStartupError(f"Cannot open SQLite database {path!r}: {exc}") from exc
        logger.info(
            "db ready",
            extra={"path": path, "journal_mode": journal, "migrations_applied": applied},
        )
        return db

    def connect(self, *, create: bool = False) -> sqlite3.Connection:
        """Connect to the database; only startup (``create=True``) may create the file.

        Runtime connections use ``mode=rw``: if the file disappears while the app runs,
        requests and ``/health`` fail (503) instead of silently starting an empty database.
        """
        target, uri = self.path, False
        if not create and self.path != ":memory:" and not self.path.startswith("file:"):
            target, uri = f"{Path(self.path).absolute().as_uri()}?mode=rw", True
        # isolation_level=None: no implicit transactions; the unit of work issues BEGIN itself.
        conn = sqlite3.connect(target, timeout=self.busy_timeout, isolation_level=None, uri=uri)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def unit_of_work(self) -> SqliteUnitOfWork:
        return SqliteUnitOfWork(self)

    def ping(self) -> bool:
        try:
            conn = self.connect()
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            logger.warning("db ping failed", extra={"path": self.path})
            return False
        return True
