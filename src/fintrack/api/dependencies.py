"""FastAPI dependencies: per-request domain services built from app resources + context.

Resources (the unit-of-work factory) are created once in ``create_app``; the actor comes
from the request context set by ``ContextMiddleware``. Routes receive a ready service and
never see storage, the actor or ``bp_id`` plumbing.
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from fintrack.context import current_actor_id
from fintrack.domain.ports import UnitOfWorkFactory
from fintrack.domain.services import (
    AccountService,
    BudgetService,
    CategoryService,
    HealthService,
    TransactionService,
)


def get_health_service(request: Request) -> HealthService:
    service = request.app.state.health_service
    if not isinstance(service, HealthService):
        raise RuntimeError("HealthService is not configured; use fintrack.api.app.create_app")
    return service


def get_uow_factory(request: Request) -> UnitOfWorkFactory:
    factory: UnitOfWorkFactory = request.app.state.uow_factory
    return factory


def get_actor_id() -> str:
    actor_id = current_actor_id()
    if actor_id is None:  # ContextMiddleware rejects such requests; defence in depth.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "X-Actor-Id header is required")
    return actor_id


Uow = Annotated[UnitOfWorkFactory, Depends(get_uow_factory)]
Actor = Annotated[str, Depends(get_actor_id)]


def get_account_service(uow: Uow, actor: Actor) -> AccountService:
    return AccountService(uow, actor)


def get_category_service(uow: Uow, actor: Actor) -> CategoryService:
    return CategoryService(uow, actor)


def get_transaction_service(uow: Uow, actor: Actor) -> TransactionService:
    return TransactionService(uow, actor)


def get_budget_service(uow: Uow, actor: Actor) -> BudgetService:
    return BudgetService(uow, actor)


Accounts = Annotated[AccountService, Depends(get_account_service)]
Categories = Annotated[CategoryService, Depends(get_category_service)]
Transactions = Annotated[TransactionService, Depends(get_transaction_service)]
Budgets = Annotated[BudgetService, Depends(get_budget_service)]
