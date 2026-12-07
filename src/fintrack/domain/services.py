"""Domain services operating on entities through ports."""

from enum import StrEnum

from fintrack.domain.models import Budget, BudgetStatus
from fintrack.domain.ports import HealthProbe, SpendingReader


class HealthState(StrEnum):
    OK = "ok"
    UNAVAILABLE = "unavailable"


class HealthService:
    def __init__(self, probe: HealthProbe) -> None:
        self._probe = probe

    def check(self) -> HealthState:
        return HealthState.OK if self._probe.ping() else HealthState.UNAVAILABLE


class BudgetService:
    """Recalculates actual spending for a budget on demand (spec.md, scenarios 1-2)."""

    def __init__(self, spending: SpendingReader) -> None:
        self._spending = spending

    def status(self, budget: Budget) -> BudgetStatus:
        spent = self._spending.total_spent(budget.category_id, budget.month, budget.currency)
        return BudgetStatus(budget=budget, spent=spent)
