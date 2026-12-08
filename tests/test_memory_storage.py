"""In-memory storage + domain services: owner isolation, budgets, atomic idempotency."""

from datetime import date
from decimal import Decimal

import pytest

from fintrack.domain.errors import (
    ConflictError,
    IdempotencyKeyReusedError,
    NotFoundError,
    ValidationError,
)
from fintrack.domain.models import IdempotencyRecord
from fintrack.domain.services import (
    AccountService,
    BudgetService,
    CategoryService,
    NewTransaction,
    TransactionService,
)
from fintrack.storage.memory import InMemoryIdempotencyStore, InMemoryStore
from tests.conftest import LogLines

DAY = date(2026, 12, 8)


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()


def _services(
    store: InMemoryStore, actor: str
) -> tuple[AccountService, CategoryService, TransactionService, BudgetService]:
    uow = store.unit_of_work
    return (
        AccountService(uow, actor),
        CategoryService(uow, actor),
        TransactionService(uow, actor),
        BudgetService(uow, actor),
    )


def test_owner_isolation(store: InMemoryStore) -> None:
    accounts, categories, transactions, _ = _services(store, "alice")
    account = accounts.create("Main", "UAH")
    food = categories.create("Food")
    other_accounts, _, other_transactions, other_budgets = _services(store, "bob")

    assert other_accounts.list_all() == []
    with pytest.raises(NotFoundError):
        other_accounts.get(account.id)
    with pytest.raises(NotFoundError):
        other_transactions.create(NewTransaction(account.id, food.id, Decimal(1), DAY), "k")
    with pytest.raises(NotFoundError):
        other_budgets.set(food.id, "2026-12", Decimal(10), "UAH")
    assert transactions.list_all() == []


def test_category_name_unique_per_owner(store: InMemoryStore) -> None:
    CategoryService(store.unit_of_work, "alice").create("Food")

    with pytest.raises(ConflictError):
        CategoryService(store.unit_of_work, "alice").create("Food")
    assert CategoryService(store.unit_of_work, "bob").create("Food").owner_id == "bob"


def test_budget_signal_over_limit_does_not_block(store: InMemoryStore) -> None:
    accounts, categories, transactions, budgets = _services(store, "alice")
    uah = accounts.create("Main", "UAH")
    usd = accounts.create("Travel", "USD")
    food = categories.create("Food")
    budgets.set(food.id, "2026-12", Decimal("100"), "UAH")

    first = transactions.create(NewTransaction(uah.id, food.id, Decimal("60"), DAY), "k1")
    transactions.create(NewTransaction(usd.id, food.id, Decimal("500"), DAY), "k2")
    second = transactions.create(NewTransaction(uah.id, food.id, Decimal("50"), DAY), "k3")

    assert first.budget_status is not None
    assert not first.budget_status.over_budget
    assert second.budget_status is not None
    assert second.budget_status.spent == Decimal("110")
    assert second.budget_status.over_budget
    after_delete = transactions.delete(second.transaction.id)
    assert after_delete.budget_status is not None
    assert not after_delete.budget_status.over_budget


def test_budget_upsert_keeps_id(store: InMemoryStore) -> None:
    _, categories, _, budgets = _services(store, "alice")
    food = categories.create("Food")

    first = budgets.set(food.id, "2026-12", Decimal(10), "UAH")
    second = budgets.set(food.id, "2026-12", Decimal(20), "UAH")

    assert second.id == first.id
    assert budgets.list_all("2026-12") == [second]


def test_negative_budget_rejected_before_storage(store: InMemoryStore) -> None:
    _, categories, _, budgets = _services(store, "alice")
    food = categories.create("Food")

    with pytest.raises(ValidationError):
        budgets.set(food.id, "2026-12", Decimal(-1), "UAH")
    assert budgets.list_all() == []


def test_idempotent_replay_and_reuse(store: InMemoryStore) -> None:
    accounts, categories, transactions, _ = _services(store, "alice")
    command = NewTransaction(
        accounts.create("M", "UAH").id, categories.create("F").id, Decimal(5), DAY
    )

    first = transactions.create(command, "key")
    replay = transactions.create(command, "key")

    assert replay == first
    assert len(transactions.list_all()) == 1
    with pytest.raises(IdempotencyKeyReusedError):
        transactions.create(
            NewTransaction(command.account_id, command.category_id, Decimal(6), DAY), "key"
        )
    # Keys are scoped per actor.
    _, _, bob_transactions, _ = _services(store, "bob")
    with pytest.raises(NotFoundError):
        bob_transactions.create(command, "key")


def test_transaction_and_key_are_atomic(
    store: InMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    accounts, categories, transactions, _ = _services(store, "alice")
    command = NewTransaction(
        accounts.create("M", "UAH").id, categories.create("F").id, Decimal(5), DAY
    )

    def broken_save(self: InMemoryIdempotencyStore, record: IdempotencyRecord) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(InMemoryIdempotencyStore, "save", broken_save)
    with pytest.raises(RuntimeError):
        transactions.create(command, "key")
    monkeypatch.undo()

    assert transactions.list_all() == []
    assert transactions.create(command, "key").transaction.id == 1


def test_storage_ops_are_logged_with_results(store: InMemoryStore, log_lines: LogLines) -> None:
    AccountService(store.unit_of_work, "alice").create("Main", "UAH")

    ops = {line["op"]: line["result"] for line in log_lines() if line["msg"] == "storage op"}
    assert ops == {"accounts.add": 1, "commit": "ok"}
