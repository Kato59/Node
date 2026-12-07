"""Domain rules: budget recalculation signals overspending without blocking."""

from decimal import Decimal

import pytest

from fintrack.domain.models import Account, Budget
from fintrack.domain.services import BudgetService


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
    status = BudgetService(_FakeSpending(Decimal("40.50"))).status(_budget())

    assert status.remaining == Decimal("59.50")
    assert not status.over_budget


def test_budget_queries_spending_in_budget_currency() -> None:
    spending = _FakeSpending(Decimal(0))

    BudgetService(spending).status(_budget())

    assert spending.calls == [(1, "2026-12", "UAH")]


def test_budget_over_limit_is_signalled() -> None:
    status = BudgetService(_FakeSpending(Decimal("120.00"))).status(_budget())

    assert status.over_budget
    assert status.remaining == Decimal("-20.00")


@pytest.mark.parametrize("currency", ["uah", "UA", "EURO"])
def test_invalid_currency_rejected(currency: str) -> None:
    with pytest.raises(ValueError, match="ISO 4217"):
        Account(id=1, name="Main", currency=currency)


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "26-12"])
def test_invalid_month_rejected(month: str) -> None:
    with pytest.raises(ValueError, match="YYYY-MM"):
        Budget(id=1, category_id=1, month=month, limit_amount=Decimal(1), currency="UAH")
