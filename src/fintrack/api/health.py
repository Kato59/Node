"""Health-check endpoint (spec.md, scenario 3)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from fintrack.api.dependencies import get_health_service
from fintrack.api.schemas import HealthResponse
from fintrack.domain.services import HealthService, HealthState

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(
    response: Response,
    service: Annotated[HealthService, Depends(get_health_service)],
) -> HealthResponse:
    state = service.check()
    if state is not HealthState.OK:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(status=state)
