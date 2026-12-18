"""Repository ports. The storage layer provides implementations.

Repositories are pure data access: they do not check ownership (the domain does) and
do not open transactions themselves; ``UnitOfWork`` is the transaction boundary.
"""

from datetime import date
from decimal import Decimal
from types import TracebackType
from typing import Protocol

from fintrack.domain.models import (
    Account,
    Budget,
    Category,
    IdempotencyRecord,
    Transaction,
)


class HealthProbe(Protocol):
    """Checks that the underlying storage is reachable."""

    def ping(self) -> bool: ...


class SpendingReader(Protocol):
    """Reads aggregated spending used to recalculate budgets.

    Only transactions whose account currency equals ``currency`` are counted:
    currency conversion is out of scope (spec.md).
    """

    def total_spent(self, category_id: int, month: str, currency: str) -> Decimal: ...


class AccountRepository(Protocol):
    def add(self, owner_id: str, name: str, currency: str) -> Account: ...
    def get(self, account_id: int) -> Account | None: ...
    def list_by_owner(self, owner_id: str) -> list[Account]: ...


class CategoryRepository(Protocol):
    def add(self, owner_id: str, name: str) -> Category: ...
    def get(self, category_id: int) -> Category | None: ...
    def find_by_name(self, owner_id: str, name: str) -> Category | None: ...
    def list_by_owner(self, owner_id: str) -> list[Category]: ...


class TransactionRepository(SpendingReader, Protocol):
    def add(
        self, account_id: int, category_id: int, amount: Decimal, on: date, note: str
    ) -> Transaction: ...
    def get(self, transaction_id: int) -> Transaction | None: ...
    def delete(self, transaction_id: int) -> None: ...
    def list_by_owner(
        self,
        owner_id: str,
        account_id: int | None = None,
        category_id: int | None = None,
        month: str | None = None,
    ) -> list[Transaction]: ...


class BudgetRepository(Protocol):
    def upsert(
        self, category_id: int, month: str, limit_amount: Decimal, currency: str
    ) -> Budget: ...
    def get(self, category_id: int, month: str) -> Budget | None: ...
    def list_by_owner(self, owner_id: str, month: str | None = None) -> list[Budget]: ...


class IdempotencyStore(Protocol):
    def get(self, actor_id: str, key: str) -> IdempotencyRecord | None: ...
    def save(self, record: IdempotencyRecord) -> None: ...


class UnitOfWork(Protocol):
    """One atomic business operation: commit on clean exit, roll back on exception."""

    @property
    def accounts(self) -> AccountRepository: ...
    @property
    def categories(self) -> CategoryRepository: ...
    @property
    def transactions(self) -> TransactionRepository: ...
    @property
    def budgets(self) -> BudgetRepository: ...
    @property
    def idempotency(self) -> IdempotencyStore: ...

    def __enter__(self) -> "UnitOfWork": ...
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


class UnitOfWorkFactory(Protocol):
    """Opens a unit of work. ``read_only=True`` promises that it only reads: the storage may
    then run it without the write lock (SQLite: ``BEGIN DEFERRED``, ADR-0007), and rejects
    writes inside it."""

    def __call__(self, *, read_only: bool = False) -> UnitOfWork: ...
