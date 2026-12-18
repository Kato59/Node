"""Domain rules: budget recalculation signals overspending without blocking."""

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from fintrack.domain.models import Account, Budget, Category, Transaction, month_of
from fintrack.domain.ports import UnitOfWork
from fintrack.domain.services import (
    AccountService,
    BudgetService,
    CategoryService,
    HealthService,
    HealthState,
    NewTransaction,
    TransactionService,
    budget_status,
)
from fintrack.storage.memory import InMemoryStore


class _FakeSpending:
    def __init__(self, spent: Decimal) -> None:
        self.spent = spent
        self.calls: list[tuple[int, str, str]] = []

    def total_spent(self, category_id: int, month: str, currency: str) -> Decimal:
        self.calls.append((category_id, month, currency))
        return self.spent


def _budget(limit: str = "100.00") -> Budget:
    return Budget(id=1, category_id=1, month="2026-12", limit_amount=Decimal(limit), currency="UAH")


def test_budget_within_limit() -> None:
    status = budget_status(_budget(), _FakeSpending(Decimal("40.50")))

    assert status.remaining == Decimal("59.50")
    assert not status.over_budget


def test_budget_queries_spending_in_budget_currency() -> None:
    spending = _FakeSpending(Decimal(0))

    budget_status(_budget(), spending)

    assert spending.calls == [(1, "2026-12", "UAH")]


def test_budget_over_limit_is_signalled() -> None:
    status = budget_status(_budget(), _FakeSpending(Decimal("120.00")))

    assert status.over_budget
    assert status.remaining == Decimal("-20.00")


@pytest.mark.parametrize("currency", ["uah", "UA", "EURO"])
def test_invalid_currency_rejected(currency: str) -> None:
    with pytest.raises(ValueError, match="ISO 4217"):
        Account(id=1, owner_id="alice", name="Main", currency=currency)


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "26-12"])
def test_invalid_month_rejected(month: str) -> None:
    with pytest.raises(ValueError, match="YYYY-MM"):
        Budget(id=1, category_id=1, month=month, limit_amount=Decimal(1), currency="UAH")


@pytest.mark.parametrize("amount", ["0", "-1", "NaN", "Infinity"])
def test_transaction_amount_must_be_positive(amount: str) -> None:
    with pytest.raises(ValueError, match="positive"):
        Transaction(id=1, account_id=1, category_id=1, amount=Decimal(amount), date=date.today())


def test_blank_name_rejected() -> None:
    with pytest.raises(ValueError, match="blank"):
        Category(id=1, owner_id="alice", name="  ")


def test_month_of_date() -> None:
    assert month_of(date(2026, 3, 9)) == "2026-03"


def test_fingerprint_ignores_amount_scale_but_not_values() -> None:
    base = NewTransaction(1, 2, Decimal("10.0"), date(2026, 12, 1), "x")

    assert (
        base.fingerprint() == NewTransaction(1, 2, Decimal("10.00"), base.date, "x").fingerprint()
    )
    assert (
        base.fingerprint() != NewTransaction(1, 2, Decimal("10.01"), base.date, "x").fingerprint()
    )
    assert base.fingerprint() != NewTransaction(1, 2, Decimal("10"), base.date, "y").fingerprint()


def test_new_transaction_is_frozen_and_slotted() -> None:
    """The fingerprint must describe the request as received: the command cannot change."""
    command = NewTransaction(1, 2, Decimal("10"), date(2026, 12, 1))

    with pytest.raises(dataclasses.FrozenInstanceError):
        command.amount = Decimal("11")  # type: ignore[misc]
    assert not hasattr(command, "__dict__"), "slotted, like the domain entities"


class _FakeProbe:
    def __init__(self, alive: bool) -> None:
        self.alive = alive

    def ping(self) -> bool:
        return self.alive


@pytest.mark.parametrize(("alive", "state"), [(True, "ok"), (False, "unavailable")])
def test_health_state_follows_probe(alive: bool, state: str) -> None:
    assert HealthService(_FakeProbe(alive)).check() == HealthState(state)


# --- read-only units of work (ADR-0007: reads run without SQLite's write lock) ------------
class _SpyFactory:
    """Records the ``read_only`` flag of every unit of work a service opens."""

    def __init__(self) -> None:
        self.store = InMemoryStore()
        self.flags: list[bool] = []

    def __call__(self, *, read_only: bool = False) -> UnitOfWork:
        self.flags.append(read_only)
        return self.store.unit_of_work(read_only=read_only)


def test_only_reading_operations_ask_for_read_only_units_of_work() -> None:
    spy = _SpyFactory()
    accounts, categories = AccountService(spy, "alice"), CategoryService(spy, "alice")
    transactions, budgets = TransactionService(spy, "alice"), BudgetService(spy, "alice")
    account = accounts.create("Main", "UAH")
    category = categories.create("Food")
    budgets.set(category.id, "2026-12", Decimal(100), "UAH")
    command = NewTransaction(account.id, category.id, Decimal(1), date(2026, 12, 8))
    created = transactions.create(command, "k1")
    writes = spy.flags.copy()
    spy.flags.clear()

    accounts.get(account.id)
    accounts.list_all()
    categories.list_all()
    transactions.list_all(month="2026-12")
    budgets.list_all("2026-12")
    budgets.status(category.id, "2026-12")
    reads = spy.flags.copy()
    spy.flags.clear()
    transactions.delete(created.transaction.id)

    assert writes == [False, False, False, False]
    assert reads == [True] * 6
    assert spy.flags == [False]
