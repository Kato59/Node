"""HTTP routes (spec.md, scenarios 1-4): translate HTTP ↔ DTO and call a domain service.

No business rules, no storage, no try/except: errors propagate to the global handlers.
"""

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Path, Query, status

from fintrack.api.dependencies import Accounts, Budgets, Categories, Transactions
from fintrack.api.schemas import (
    MONTH_PATTERN,
    AccountIn,
    AccountOut,
    BudgetIn,
    BudgetOut,
    BudgetStatusOut,
    CategoryIn,
    CategoryOut,
    TransactionIn,
    TransactionOut,
    TransactionResultOut,
)
from fintrack.domain.services import NewTransaction

PathId = Annotated[int, Path(gt=0)]
PathMonth = Annotated[str, Path(pattern=MONTH_PATTERN)]
QueryMonth = Annotated[str | None, Query(pattern=MONTH_PATTERN)]
QueryId = Annotated[int | None, Query(gt=0)]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=255)]

router = APIRouter()


# --- Accounts ---------------------------------------------------------------------------
@router.post("/accounts", status_code=status.HTTP_201_CREATED, tags=["accounts"])
def create_account(body: AccountIn, service: Accounts) -> AccountOut:
    return AccountOut.of(service.create(body.name, body.currency))


@router.get("/accounts", tags=["accounts"])
def list_accounts(service: Accounts) -> list[AccountOut]:
    return [AccountOut.of(account) for account in service.list_all()]


@router.get("/accounts/{account_id}", tags=["accounts"])
def get_account(account_id: PathId, service: Accounts) -> AccountOut:
    return AccountOut.of(service.get(account_id))


# --- Categories -------------------------------------------------------------------------
@router.post("/categories", status_code=status.HTTP_201_CREATED, tags=["categories"])
def create_category(body: CategoryIn, service: Categories) -> CategoryOut:
    return CategoryOut.of(service.create(body.name))


@router.get("/categories", tags=["categories"])
def list_categories(service: Categories) -> list[CategoryOut]:
    return [CategoryOut.of(category) for category in service.list_all()]


# --- Transactions -----------------------------------------------------------------------
@router.post("/transactions", status_code=status.HTTP_201_CREATED, tags=["transactions"])
def create_transaction(
    body: TransactionIn, service: Transactions, idempotency_key: IdempotencyKey = None
) -> TransactionResultOut:
    if not idempotency_key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Idempotency-Key header is required")
    command = NewTransaction(body.account_id, body.category_id, body.amount, body.date, body.note)
    return TransactionResultOut.of(service.create(command, idempotency_key))


@router.get("/transactions", tags=["transactions"])
def list_transactions(
    service: Transactions,
    account_id: QueryId = None,
    category_id: QueryId = None,
    month: QueryMonth = None,
) -> list[TransactionOut]:
    return [TransactionOut.of(tx) for tx in service.list_all(account_id, category_id, month)]


@router.delete("/transactions/{transaction_id}", tags=["transactions"])
def delete_transaction(transaction_id: PathId, service: Transactions) -> TransactionResultOut:
    return TransactionResultOut.of(service.delete(transaction_id))


# --- Budgets ----------------------------------------------------------------------------
@router.put("/budgets/{category_id}/{month}", tags=["budgets"])
def set_budget(
    category_id: PathId, month: PathMonth, body: BudgetIn, service: Budgets
) -> BudgetOut:
    return BudgetOut.of(service.set(category_id, month, body.limit_amount, body.currency))


@router.get("/budgets", tags=["budgets"])
def list_budgets(service: Budgets, month: QueryMonth = None) -> list[BudgetOut]:
    return [BudgetOut.of(budget) for budget in service.list_all(month)]


@router.get("/budgets/{category_id}/{month}/status", tags=["budgets"])
def budget_status(category_id: PathId, month: PathMonth, service: Budgets) -> BudgetStatusOut:
    return BudgetStatusOut.of(service.status(category_id, month))
