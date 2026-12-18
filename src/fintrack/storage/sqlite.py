"""SQLite storage (stage B): repositories and the domain ``UnitOfWork`` over ``fintrack_store``.

The SQL of FinTrack (schema mapping, queries) lives here; the generic SQLite mechanics —
connection factory, ``BEGIN IMMEDIATE`` … ``COMMIT``/``ROLLBACK``, retries of transient
``database is locked/busy`` errors, numbered migrations — live in the ``fintrack_store``
library (ADR-0007). This module only uses its public API and translates its errors into
domain errors (``ConflictError``, ``ValidationError``, ``StorageUnavailableError`` → HTTP 503).
Dependencies (store, connector) are injected; they are assembled in ``fintrack.main``.
"""

import json
import logging
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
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
from fintrack_store import (
    IntegrityViolationError,
    SqliteConnector,
    Store,
    StoreError,
    StoreUnavailableError,
    apply_migrations,
    load_migrations,
)
from fintrack_store import (
    Transaction as StoreTransaction,
)

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
type MigrationTable = Literal["schema_migrations", "data_migrations"]


class StorageStartupError(RuntimeError):
    """The database could not be opened or verified at startup (fail-fast)."""


@contextmanager
def _domain_errors() -> Iterator[None]:
    """Translate ``fintrack_store`` errors into domain errors (the API maps those to HTTP)."""
    try:
        yield
    except IntegrityViolationError as exc:
        if exc.unique:
            raise ConflictError("Resource already exists") from exc
        raise ValidationError("Data violates a storage constraint") from exc
    except StoreUnavailableError as exc:
        raise StorageUnavailableError("Storage is temporarily unavailable") from exc


class _Session:
    """The active store transaction of one unit of work, seen through domain errors."""

    def __init__(self) -> None:
        self.tx: StoreTransaction | None = None

    def run(self, op: str, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        if self.tx is None:
            raise RuntimeError("Unit of work is not active")
        with _domain_errors():
            return self.tx.run(op, sql, params)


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
    """Implements ``fintrack.domain.ports.UnitOfWork`` over one ``fintrack_store`` transaction."""

    def __init__(self, store: Store, *, read_only: bool = False) -> None:
        self._store = store
        self._read_only = read_only
        self._session = _Session()
        self.accounts = SqliteAccountRepository(self._session)
        self.categories = SqliteCategoryRepository(self._session)
        self.transactions = SqliteTransactionRepository(self._session)
        self.budgets = SqliteBudgetRepository(self._session)
        self.idempotency = SqliteIdempotencyStore(self._session)

    def __enter__(self) -> "SqliteUnitOfWork":
        tx = self._store.transaction(read_only=self._read_only)
        with _domain_errors():
            self._session.tx = tx.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        tx, self._session.tx = self._session.tx, None
        if tx is not None:
            with _domain_errors():
                tx.__exit__(exc_type, exc, tb)


class SqliteDatabase:
    """Database resource: build with ``open`` at startup; also a ``HealthProbe``.

    Receives its dependencies — the ``fintrack_store.Store`` (runtime connections, retries,
    clock, logger) and the ``SqliteConnector`` (startup connection that may create the
    file) — from the composition root, ``fintrack.main.build_database``.
    """

    def __init__(self, store: Store, connector: SqliteConnector) -> None:
        self._store = store
        self._connector = connector

    @property
    def path(self) -> str:
        return self._connector.path

    @classmethod
    def open(
        cls,
        store: Store,
        connector: SqliteConnector,
        *,
        migrations_dir: Path = MIGRATIONS_DIR,
    ) -> "SqliteDatabase":
        """Create/configure the file, apply DDL migrations, verify (startup; fail-fast).

        Applies only the DDL migrations (``NNNN_*.sql``) before the app serves traffic —
        ``/health`` cannot be 200 until this returns. Indexes, data migrations and seed are
        separate steps (``python -m fintrack.ops``). Raises ``StorageStartupError``.
        """
        path = connector.path
        try:
            migrations = load_migrations(migrations_dir)
            conn = connector.bootstrap()
            try:
                journal = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                table: MigrationTable = "schema_migrations"
                applied = apply_migrations(conn, migrations, table, logger=logger)
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except (sqlite3.Error, StoreError) as exc:
            logger.critical("db startup failed", extra={"path": path, "error": str(exc)})
            raise StorageStartupError(f"Cannot open SQLite database {path!r}: {exc}") from exc
        logger.info(
            "db ready",
            extra={"path": path, "journal_mode": journal, "migrations_applied": applied},
        )
        return cls(store, connector)

    def connect(self) -> sqlite3.Connection:
        """A raw runtime connection, for maintenance steps (``fintrack.ops``); caller closes."""
        return self._store.connect()

    def unit_of_work(self, *, read_only: bool = False) -> SqliteUnitOfWork:
        return SqliteUnitOfWork(self._store, read_only=read_only)

    def ping(self) -> bool:
        return self._store.ping()
