"""Domain entities (see the ER diagram in spec.md)."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fintrack.domain.errors import ValidationError

_ISO_4217 = re.compile(r"^[A-Z]{3}$")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def validate_currency(code: str) -> str:
    """Return the ISO 4217 code unchanged or raise ``ValidationError``."""
    if not _ISO_4217.fullmatch(code):
        raise ValidationError(f"Invalid ISO 4217 currency code: {code!r}")
    return code


def validate_month(month: str) -> str:
    """Return a ``YYYY-MM`` month string unchanged or raise ``ValidationError``."""
    if not _MONTH.fullmatch(month):
        raise ValidationError(f"Invalid month, expected YYYY-MM: {month!r}")
    return month


def validate_name(name: str) -> str:
    """Return a non-blank name unchanged or raise ``ValidationError``."""
    if not name.strip():
        raise ValidationError("Name must not be blank")
    return name


def month_of(day: date) -> str:
    """``YYYY-MM`` month a transaction date belongs to (budget period)."""
    return f"{day.year:04d}-{day.month:02d}"


@dataclass(frozen=True, slots=True)
class Account:
    id: int
    owner_id: str
    name: str
    currency: str

    def __post_init__(self) -> None:
        validate_name(self.name)
        validate_currency(self.currency)


@dataclass(frozen=True, slots=True)
class Category:
    id: int
    owner_id: str
    name: str

    def __post_init__(self) -> None:
        validate_name(self.name)


@dataclass(frozen=True, slots=True)
class Transaction:
    """An expense: ``amount`` is always positive, in the currency of its account."""

    id: int
    account_id: int
    category_id: int
    amount: Decimal
    date: date
    note: str = ""

    def __post_init__(self) -> None:
        if not self.amount.is_finite() or self.amount <= 0:
            raise ValidationError("Transaction amount must be a positive number")

    @property
    def month(self) -> str:
        return month_of(self.date)


@dataclass(frozen=True, slots=True)
class Budget:
    id: int
    category_id: int
    month: str
    limit_amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        validate_month(self.month)
        validate_currency(self.currency)
        if not self.limit_amount.is_finite() or self.limit_amount < 0:
            raise ValidationError("Budget limit must be non-negative")


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    """Actual spending against a budget. Exceeding the limit is a signal, not a block."""

    budget: Budget
    spent: Decimal

    @property
    def remaining(self) -> Decimal:
        return self.budget.limit_amount - self.spent

    @property
    def over_budget(self) -> bool:
        return self.spent > self.budget.limit_amount


@dataclass(frozen=True, slots=True)
class TransactionResult:
    """Outcome of creating/deleting a transaction: the transaction and its budget signal."""

    transaction: Transaction
    budget_status: BudgetStatus | None


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    """Stored outcome of ``POST /transactions`` for a given ``(actor_id, key)``."""

    actor_id: str
    key: str
    request_hash: str
    result: TransactionResult
