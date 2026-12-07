"""Repository ports. The storage layer provides implementations."""

from decimal import Decimal
from typing import Protocol


class HealthProbe(Protocol):
    """Checks that the underlying storage is reachable."""

    def ping(self) -> bool: ...


class SpendingReader(Protocol):
    """Reads aggregated spending used to recalculate budgets.

    Only transactions whose account currency equals ``currency`` are counted:
    currency conversion is out of scope (spec.md).
    """

    def total_spent(self, category_id: int, month: str, currency: str) -> Decimal: ...
