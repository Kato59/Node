"""Unit tests for ``fintrack.domain.models``: 100% branch coverage + mutation-killing edges.

Pure functions and value objects only — no I/O, no mocks (spec.md, "Тестування").
"""

import dataclasses
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from fintrack.domain.errors import ValidationError
from fintrack.domain.models import (
    Account,
    Budget,
    BudgetStatus,
    Category,
    IdempotencyRecord,
    Transaction,
    TransactionResult,
    month_of,
    validate_currency,
    validate_month,
    validate_name,
)


def _budget(limit: str = "100", month: str = "2026-12", currency: str = "UAH") -> Budget:
    return Budget(id=1, category_id=1, month=month, limit_amount=Decimal(limit), currency=currency)


def _tx(amount: str = "10", day: date = date(2026, 12, 8)) -> Transaction:
    return Transaction(id=1, account_id=1, category_id=1, amount=Decimal(amount), date=day)


# --- validate_currency -----------------------------------------------------------------
@pytest.mark.parametrize("code", ["UAH", "USD", "EUR"])
def test_validate_currency_returns_code_unchanged(code: str) -> None:
    assert validate_currency(code) == code


@pytest.mark.parametrize("code", ["", "uah", "Uah", "US", "USDD", "U1D", " USD", "USD\n"])
def test_validate_currency_rejects_non_iso_4217(code: str) -> None:
    with pytest.raises(ValidationError, match="ISO 4217"):
        validate_currency(code)


# --- validate_month --------------------------------------------------------------------
@pytest.mark.parametrize("month", ["2026-01", "2026-09", "2026-10", "2026-12", "0001-01"])
def test_validate_month_returns_month_unchanged(month: str) -> None:
    assert validate_month(month) == month


@pytest.mark.parametrize(
    "month", ["", "2026-00", "2026-13", "2026-1", "26-01", "2026/01", "2026-01-01", "2026-01\n"]
)
def test_validate_month_rejects_invalid(month: str) -> None:
    with pytest.raises(ValidationError, match="YYYY-MM"):
        validate_month(month)


# --- validate_name ---------------------------------------------------------------------
@pytest.mark.parametrize("name", ["Food", " Food ", "x"])
def test_validate_name_returns_name_unchanged(name: str) -> None:
    assert validate_name(name) == name


@pytest.mark.parametrize("name", ["", " ", "\t\n"])
def test_validate_name_rejects_blank(name: str) -> None:
    with pytest.raises(ValidationError, match="blank"):
        validate_name(name)


# --- month_of --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 1, 1), "2026-01"),
        (date(2026, 12, 31), "2026-12"),
        (date(2026, 10, 15), "2026-10"),
        (date(5, 3, 9), "0005-03"),  # zero-padded year and month
    ],
)
def test_month_of(day: date, expected: str) -> None:
    assert month_of(day) == expected


# --- Account / Category ----------------------------------------------------------------
def test_account_valid() -> None:
    account = Account(id=1, owner_id="alice", name="Main", currency="UAH")

    assert (account.name, account.currency) == ("Main", "UAH")


@pytest.mark.parametrize(("name", "currency"), [(" ", "UAH"), ("Main", "uah")])
def test_account_invalid(name: str, currency: str) -> None:
    with pytest.raises(ValidationError):
        Account(id=1, owner_id="alice", name=name, currency=currency)


def test_category_valid_and_blank_name_rejected() -> None:
    assert Category(id=1, owner_id="alice", name="Food").name == "Food"
    with pytest.raises(ValidationError):
        Category(id=1, owner_id="alice", name="  ")


# --- Transaction -----------------------------------------------------------------------
@pytest.mark.parametrize("amount", ["0.01", "0.5", "1", "1000000"])
def test_transaction_accepts_positive_amount(amount: str) -> None:
    tx = _tx(amount)

    assert tx.amount == Decimal(amount)
    assert tx.note == ""


@pytest.mark.parametrize("amount", ["0", "-0", "-0.01", "-1", "Infinity", "-Infinity", "NaN"])
def test_transaction_rejects_non_positive_or_non_finite_amount(amount: str) -> None:
    with pytest.raises(ValidationError, match="positive"):
        _tx(amount)


def test_transaction_month_is_month_of_date() -> None:
    assert _tx(day=date(2026, 3, 31)).month == "2026-03"


# --- Budget ----------------------------------------------------------------------------
@pytest.mark.parametrize("limit", ["0", "0.5", "1", "100"])
def test_budget_accepts_non_negative_limit(limit: str) -> None:
    assert _budget(limit).limit_amount == Decimal(limit)


@pytest.mark.parametrize("limit", ["-0.01", "-0.5", "-1", "Infinity", "-Infinity", "NaN"])
def test_budget_rejects_negative_or_non_finite_limit(limit: str) -> None:
    with pytest.raises(ValidationError, match="non-negative"):
        _budget(limit)


@pytest.mark.parametrize(("month", "currency"), [("2026-13", "UAH"), ("2026-12", "uah")])
def test_budget_validates_month_and_currency(month: str, currency: str) -> None:
    with pytest.raises(ValidationError):
        _budget(month=month, currency=currency)


# --- BudgetStatus: the `spent <= limit` boundary ---------------------------------------
@pytest.mark.parametrize(
    ("limit", "spent", "remaining", "over"),
    [
        ("100", "30", "70", False),
        ("100", "99.99", "0.01", False),
        ("100", "100", "0", False),  # exactly at the limit is NOT over budget
        ("100", "100.01", "-0.01", True),
        ("100", "130", "-30", True),
        ("0", "0", "0", False),
        ("0", "0.01", "-0.01", True),
    ],
)
def test_budget_status(limit: str, spent: str, remaining: str, over: bool) -> None:
    status = BudgetStatus(budget=_budget(limit), spent=Decimal(spent))

    assert status.remaining == Decimal(remaining)
    assert status.over_budget is over


# --- Value-object guarantees: frozen + slots -------------------------------------------
def _instances() -> list[Any]:
    tx = _tx()
    status = BudgetStatus(budget=_budget(), spent=Decimal("1"))
    result = TransactionResult(transaction=tx, budget_status=status)
    return [
        Account(id=1, owner_id="alice", name="Main", currency="UAH"),
        Category(id=1, owner_id="alice", name="Food"),
        tx,
        _budget(),
        status,
        result,
        TransactionResult(transaction=tx, budget_status=None),
        IdempotencyRecord(actor_id="alice", key="k", request_hash="h", result=result),
    ]


@pytest.mark.parametrize("obj", _instances(), ids=lambda o: type(o).__name__)
def test_models_are_frozen_and_slotted(obj: Any) -> None:
    field = dataclasses.fields(obj)[0].name

    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(obj, field, getattr(obj, field))
    assert not hasattr(obj, "__dict__")
