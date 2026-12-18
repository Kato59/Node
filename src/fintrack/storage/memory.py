"""In-memory storage (stage A): implements the domain ports without a database.

A unit of work holds a process-wide re-entrant lock (serializable, like SQLite's
``BEGIN IMMEDIATE``) and restores a snapshot of all tables if the work raises, so a
transaction and its idempotency key are written atomically. Every repository
operation is logged at DEBUG with its result; ``bp_id`` is added by the log filter.
"""

import logging
import threading
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import TracebackType

from fintrack.domain.models import (
    Account,
    Budget,
    Category,
    IdempotencyRecord,
    Transaction,
)

logger = logging.getLogger(__name__)


def _log(op: str, result: object) -> None:
    logger.debug("storage op", extra={"op": op, "result": result})


@dataclass
class _Tables:
    accounts: dict[int, Account] = field(default_factory=dict)
    categories: dict[int, Category] = field(default_factory=dict)
    transactions: dict[int, Transaction] = field(default_factory=dict)
    budgets: dict[tuple[int, str], Budget] = field(default_factory=dict)
    idempotency: dict[tuple[str, str], IdempotencyRecord] = field(default_factory=dict)
    last_id: dict[str, int] = field(default_factory=dict)

    def next_id(self, table: str) -> int:
        self.last_id[table] = self.last_id.get(table, 0) + 1
        return self.last_id[table]

    def snapshot(self) -> "_Tables":
        # Entities are frozen dataclasses, so shallow copies of the dicts are enough.
        return _Tables(
            dict(self.accounts),
            dict(self.categories),
            dict(self.transactions),
            dict(self.budgets),
            dict(self.idempotency),
            dict(self.last_id),
        )

    def restore(self, backup: "_Tables") -> None:
        self.accounts = backup.accounts
        self.categories = backup.categories
        self.transactions = backup.transactions
        self.budgets = backup.budgets
        self.idempotency = backup.idempotency
        self.last_id = backup.last_id


class InMemoryAccountRepository:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def add(self, owner_id: str, name: str, currency: str) -> Account:
        account = Account(self._t.next_id("account"), owner_id, name, currency)
        self._t.accounts[account.id] = account
        _log("accounts.add", account.id)
        return account

    def get(self, account_id: int) -> Account | None:
        account = self._t.accounts.get(account_id)
        _log("accounts.get", account is not None)
        return account

    def list_by_owner(self, owner_id: str) -> list[Account]:
        rows = [a for a in self._t.accounts.values() if a.owner_id == owner_id]
        _log("accounts.list_by_owner", len(rows))
        return rows


class InMemoryCategoryRepository:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def add(self, owner_id: str, name: str) -> Category:
        category = Category(self._t.next_id("category"), owner_id, name)
        self._t.categories[category.id] = category
        _log("categories.add", category.id)
        return category

    def get(self, category_id: int) -> Category | None:
        category = self._t.categories.get(category_id)
        _log("categories.get", category is not None)
        return category

    def find_by_name(self, owner_id: str, name: str) -> Category | None:
        found = next(
            (c for c in self._t.categories.values() if c.owner_id == owner_id and c.name == name),
            None,
        )
        _log("categories.find_by_name", found is not None)
        return found

    def list_by_owner(self, owner_id: str) -> list[Category]:
        rows = [c for c in self._t.categories.values() if c.owner_id == owner_id]
        _log("categories.list_by_owner", len(rows))
        return rows


class InMemoryTransactionRepository:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def add(
        self, account_id: int, category_id: int, amount: Decimal, on: date, note: str
    ) -> Transaction:
        tx = Transaction(self._t.next_id("transaction"), account_id, category_id, amount, on, note)
        self._t.transactions[tx.id] = tx
        _log("transactions.add", tx.id)
        return tx

    def get(self, transaction_id: int) -> Transaction | None:
        tx = self._t.transactions.get(transaction_id)
        _log("transactions.get", tx is not None)
        return tx

    def delete(self, transaction_id: int) -> None:
        removed = self._t.transactions.pop(transaction_id, None)
        _log("transactions.delete", removed is not None)

    def list_by_owner(
        self,
        owner_id: str,
        account_id: int | None = None,
        category_id: int | None = None,
        month: str | None = None,
    ) -> list[Transaction]:
        owned = {a.id for a in self._t.accounts.values() if a.owner_id == owner_id}
        rows = sorted(
            (
                tx
                for tx in self._t.transactions.values()
                if tx.account_id in owned
                and (account_id is None or tx.account_id == account_id)
                and (category_id is None or tx.category_id == category_id)
                and (month is None or tx.month == month)
            ),
            key=lambda tx: (tx.date, tx.id),
        )
        _log("transactions.list_by_owner", len(rows))
        return rows

    def total_spent(self, category_id: int, month: str, currency: str) -> Decimal:
        total = sum(
            (
                tx.amount
                for tx in self._t.transactions.values()
                if tx.category_id == category_id
                and tx.month == month
                and self._t.accounts[tx.account_id].currency == currency
            ),
            start=Decimal(0),
        )
        _log("transactions.total_spent", total)
        return total


class InMemoryBudgetRepository:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def upsert(self, category_id: int, month: str, limit_amount: Decimal, currency: str) -> Budget:
        existing = self._t.budgets.get((category_id, month))
        budget_id = existing.id if existing is not None else self._t.next_id("budget")
        budget = Budget(budget_id, category_id, month, limit_amount, currency)
        self._t.budgets[(category_id, month)] = budget
        _log("budgets.upsert", budget.id)
        return budget

    def get(self, category_id: int, month: str) -> Budget | None:
        budget = self._t.budgets.get((category_id, month))
        _log("budgets.get", budget is not None)
        return budget

    def list_by_owner(self, owner_id: str, month: str | None = None) -> list[Budget]:
        owned = {c.id for c in self._t.categories.values() if c.owner_id == owner_id}
        rows = sorted(
            (
                b
                for b in self._t.budgets.values()
                if b.category_id in owned and (month is None or b.month == month)
            ),
            key=lambda b: (b.month, b.category_id),
        )
        _log("budgets.list_by_owner", len(rows))
        return rows


class InMemoryIdempotencyStore:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def get(self, actor_id: str, key: str) -> IdempotencyRecord | None:
        record = self._t.idempotency.get((actor_id, key))
        _log("idempotency.get", record is not None)
        return record

    def save(self, record: IdempotencyRecord) -> None:
        self._t.idempotency[(record.actor_id, record.key)] = record
        _log("idempotency.save", record.result.transaction.id)


class InMemoryUnitOfWork:
    """Implements ``fintrack.domain.ports.UnitOfWork``."""

    def __init__(self, tables: _Tables, lock: threading.RLock) -> None:
        self._tables = tables
        self._lock = lock
        self._backup: _Tables | None = None
        self.accounts = InMemoryAccountRepository(tables)
        self.categories = InMemoryCategoryRepository(tables)
        self.transactions = InMemoryTransactionRepository(tables)
        self.budgets = InMemoryBudgetRepository(tables)
        self.idempotency = InMemoryIdempotencyStore(tables)

    def __enter__(self) -> "InMemoryUnitOfWork":
        self._lock.acquire()
        self._backup = self._tables.snapshot()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is not None and self._backup is not None:
                self._tables.restore(self._backup)
                _log("rollback", exc_type.__name__)
            else:
                _log("commit", "ok")
        finally:
            self._backup = None
            self._lock.release()


class InMemoryStore:
    """Process-wide in-memory database; also a ``HealthProbe`` (always reachable)."""

    def __init__(self) -> None:
        self._tables = _Tables()
        self._lock = threading.RLock()

    def unit_of_work(self, *, read_only: bool = False) -> InMemoryUnitOfWork:
        """``read_only`` is accepted for the port; one lock serves reads and writes here."""
        return InMemoryUnitOfWork(self._tables, self._lock)

    def ping(self) -> bool:
        return True
