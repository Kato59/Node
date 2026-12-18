"""Domain services: business operations and access rules, over ports only.

Each service is built per request with the acting user (``actor_id``) and a
``UnitOfWorkFactory``; every operation runs in one unit of work. Resources owned by
another actor are reported as ``NotFoundError``, so their existence does not leak.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from fintrack.domain.errors import ConflictError, IdempotencyKeyReusedError, NotFoundError
from fintrack.domain.models import (
    Account,
    Budget,
    BudgetStatus,
    Category,
    IdempotencyRecord,
    Transaction,
    TransactionResult,
    validate_currency,
    validate_month,
    validate_name,
)
from fintrack.domain.ports import HealthProbe, SpendingReader, UnitOfWork, UnitOfWorkFactory

logger = logging.getLogger(__name__)


class HealthState(StrEnum):
    OK = "ok"
    UNAVAILABLE = "unavailable"


class HealthService:
    def __init__(self, probe: HealthProbe) -> None:
        self._probe = probe

    def check(self) -> HealthState:
        return HealthState.OK if self._probe.ping() else HealthState.UNAVAILABLE


def budget_status(budget: Budget, spending: SpendingReader) -> BudgetStatus:
    """Recalculate actual spending for a budget (spec.md: spent counts budget currency only)."""
    spent = spending.total_spent(budget.category_id, budget.month, budget.currency)
    return BudgetStatus(budget=budget, spent=spent)


def _owned_account(uow: UnitOfWork, actor_id: str, account_id: int) -> Account:
    account = uow.accounts.get(account_id)
    if account is None or account.owner_id != actor_id:
        raise NotFoundError(f"Account {account_id} not found")
    return account


def _owned_category(uow: UnitOfWork, actor_id: str, category_id: int) -> Category:
    category = uow.categories.get(category_id)
    if category is None or category.owner_id != actor_id:
        raise NotFoundError(f"Category {category_id} not found")
    return category


def _status_for(uow: UnitOfWork, category_id: int, month: str) -> BudgetStatus | None:
    budget = uow.budgets.get(category_id, month)
    return None if budget is None else budget_status(budget, uow.transactions)


class _ActorScopedService:
    def __init__(self, uow: UnitOfWorkFactory, actor_id: str) -> None:
        self._uow = uow
        self._actor_id = actor_id


class AccountService(_ActorScopedService):
    def create(self, name: str, currency: str) -> Account:
        validate_name(name)
        validate_currency(currency)
        with self._uow() as uow:
            account = uow.accounts.add(self._actor_id, name, currency)
        logger.info("account created", extra={"account_id": account.id})
        return account

    def get(self, account_id: int) -> Account:
        with self._uow(read_only=True) as uow:
            return _owned_account(uow, self._actor_id, account_id)

    def list_all(self) -> list[Account]:
        with self._uow(read_only=True) as uow:
            return uow.accounts.list_by_owner(self._actor_id)


class CategoryService(_ActorScopedService):
    def create(self, name: str) -> Category:
        validate_name(name)
        with self._uow() as uow:
            if uow.categories.find_by_name(self._actor_id, name) is not None:
                raise ConflictError(f"Category {name!r} already exists")
            category = uow.categories.add(self._actor_id, name)
        logger.info("category created", extra={"category_id": category.id})
        return category

    def list_all(self) -> list[Category]:
        with self._uow(read_only=True) as uow:
            return uow.categories.list_by_owner(self._actor_id)


@dataclass(frozen=True, slots=True)
class NewTransaction:
    account_id: int
    category_id: int
    amount: Decimal
    date: date
    note: str = ""

    def fingerprint(self) -> str:
        """Stable hash of the request; equal amounts (``10.0`` vs ``10.00``) hash equally."""
        canonical = "|".join(
            (
                str(self.account_id),
                str(self.category_id),
                format(self.amount.normalize(), "f"),
                self.date.isoformat(),
                self.note,
            )
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


class TransactionService(_ActorScopedService):
    def create(self, command: NewTransaction, idempotency_key: str) -> TransactionResult:
        """Create an expense once per ``idempotency_key``; a replay returns the stored result.

        Over-budget is a signal in the result, never a reason to reject the transaction.
        The key is saved in the same unit of work as the transaction (atomic).
        """
        request_hash = command.fingerprint()
        with self._uow() as uow:
            stored = uow.idempotency.get(self._actor_id, idempotency_key)
            if stored is not None:
                if stored.request_hash != request_hash:
                    raise IdempotencyKeyReusedError(
                        "Idempotency-Key was already used with a different request body"
                    )
                logger.info(
                    "idempotent replay",
                    extra={"transaction_id": stored.result.transaction.id},
                )
                return stored.result

            _owned_account(uow, self._actor_id, command.account_id)
            _owned_category(uow, self._actor_id, command.category_id)
            transaction = uow.transactions.add(
                command.account_id, command.category_id, command.amount, command.date, command.note
            )
            result = TransactionResult(
                transaction, _status_for(uow, command.category_id, transaction.month)
            )
            uow.idempotency.save(
                IdempotencyRecord(self._actor_id, idempotency_key, request_hash, result)
            )
        _log_result("transaction created", result)
        return result

    def list_all(
        self,
        account_id: int | None = None,
        category_id: int | None = None,
        month: str | None = None,
    ) -> list[Transaction]:
        if month is not None:
            validate_month(month)
        with self._uow(read_only=True) as uow:
            if account_id is not None:
                _owned_account(uow, self._actor_id, account_id)
            if category_id is not None:
                _owned_category(uow, self._actor_id, category_id)
            return uow.transactions.list_by_owner(self._actor_id, account_id, category_id, month)

    def delete(self, transaction_id: int) -> TransactionResult:
        """Delete and return the removed transaction with the recalculated budget status."""
        with self._uow() as uow:
            transaction = uow.transactions.get(transaction_id)
            if transaction is None or _owner_of(uow, transaction) != self._actor_id:
                raise NotFoundError(f"Transaction {transaction_id} not found")
            uow.transactions.delete(transaction_id)
            result = TransactionResult(
                transaction, _status_for(uow, transaction.category_id, transaction.month)
            )
        _log_result("transaction deleted", result)
        return result


def _owner_of(uow: UnitOfWork, transaction: Transaction) -> str | None:
    account = uow.accounts.get(transaction.account_id)
    return None if account is None else account.owner_id


def _log_result(message: str, result: TransactionResult) -> None:
    status = result.budget_status
    logger.info(
        message,
        extra={
            "transaction_id": result.transaction.id,
            "over_budget": None if status is None else status.over_budget,
        },
    )


class BudgetService(_ActorScopedService):
    def set(self, category_id: int, month: str, limit_amount: Decimal, currency: str) -> Budget:
        """Create or replace the monthly limit of a category (upsert)."""
        validate_month(month)
        validate_currency(currency)
        # Entity invariants (non-negative, finite limit) are checked before touching storage.
        Budget(0, category_id, month, limit_amount, currency)
        with self._uow() as uow:
            _owned_category(uow, self._actor_id, category_id)
            budget = uow.budgets.upsert(category_id, month, limit_amount, currency)
        logger.info("budget set", extra={"budget_id": budget.id, "month": month})
        return budget

    def list_all(self, month: str | None = None) -> list[Budget]:
        if month is not None:
            validate_month(month)
        with self._uow(read_only=True) as uow:
            return uow.budgets.list_by_owner(self._actor_id, month)

    def status(self, category_id: int, month: str) -> BudgetStatus:
        validate_month(month)
        with self._uow(read_only=True) as uow:
            _owned_category(uow, self._actor_id, category_id)
            status = _status_for(uow, category_id, month)
        if status is None:
            raise NotFoundError(f"Budget for category {category_id} in {month} not found")
        return status
