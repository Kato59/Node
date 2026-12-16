"""Pydantic DTOs exposed over HTTP. Money is ``Decimal`` (serialized as a JSON string)."""

import datetime as dt
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from fintrack.domain.models import (
    Account,
    Budget,
    BudgetStatus,
    Category,
    Transaction,
    TransactionResult,
)
from fintrack.domain.services import HealthState

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"

Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$", examples=["UAH"])]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Id = Annotated[int, Field(gt=0)]
Money = Annotated[Decimal, Field(max_digits=18, decimal_places=4, examples=["125.50"])]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(BaseModel):
    status: HealthState


class VersionResponse(BaseModel):
    sha: str
    version: str


class AccountIn(_In):
    name: Name
    currency: Currency


class AccountOut(BaseModel):
    id: int
    name: str
    currency: str

    @classmethod
    def of(cls, account: Account) -> Self:
        return cls(id=account.id, name=account.name, currency=account.currency)


class CategoryIn(_In):
    name: Name


class CategoryOut(BaseModel):
    id: int
    name: str

    @classmethod
    def of(cls, category: Category) -> Self:
        return cls(id=category.id, name=category.name)


class TransactionIn(_In):
    account_id: Id
    category_id: Id
    amount: Annotated[Money, Field(gt=0)]
    date: dt.date
    note: Annotated[str, Field(max_length=500)] = ""


class TransactionOut(BaseModel):
    id: int
    account_id: int
    category_id: int
    amount: Decimal
    date: dt.date
    note: str

    @classmethod
    def of(cls, tx: Transaction) -> Self:
        return cls(
            id=tx.id,
            account_id=tx.account_id,
            category_id=tx.category_id,
            amount=tx.amount,
            date=tx.date,
            note=tx.note,
        )


class BudgetIn(_In):
    limit_amount: Annotated[Money, Field(ge=0)]
    currency: Currency


class BudgetOut(BaseModel):
    id: int
    category_id: int
    month: str
    limit_amount: Decimal
    currency: str

    @classmethod
    def of(cls, budget: Budget) -> Self:
        return cls(
            id=budget.id,
            category_id=budget.category_id,
            month=budget.month,
            limit_amount=budget.limit_amount,
            currency=budget.currency,
        )


class BudgetStatusOut(BaseModel):
    category_id: int
    month: str
    currency: str
    limit_amount: Decimal
    spent: Decimal
    remaining: Decimal
    over_budget: bool

    @classmethod
    def of(cls, status: BudgetStatus) -> Self:
        return cls(
            category_id=status.budget.category_id,
            month=status.budget.month,
            currency=status.budget.currency,
            limit_amount=status.budget.limit_amount,
            spent=status.spent,
            remaining=status.remaining,
            over_budget=status.over_budget,
        )


class TransactionResultOut(BaseModel):
    transaction: TransactionOut
    budget_status: BudgetStatusOut | None

    @classmethod
    def of(cls, result: TransactionResult) -> Self:
        status = result.budget_status
        return cls(
            transaction=TransactionOut.of(result.transaction),
            budget_status=None if status is None else BudgetStatusOut.of(status),
        )
