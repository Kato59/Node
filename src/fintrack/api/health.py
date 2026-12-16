"""Infrastructure endpoints: health check (spec.md, scenario 3) and deployed version (Task 4).

Both are public (``PUBLIC_PATHS``): no ``X-Actor-Id`` required.
"""

import os
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from fintrack import __version__
from fintrack.api.dependencies import get_health_service
from fintrack.api.schemas import HealthResponse, VersionResponse
from fintrack.domain.services import HealthService, HealthState

GIT_SHA_ENV = "GIT_SHA"
UNKNOWN_SHA = "unknown"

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


@router.get("/version", response_model=VersionResponse)
def version() -> VersionResponse:
    """Commit SHA baked into the image at build time (``--build-arg GIT_SHA``); CD compares it."""
    return VersionResponse(sha=os.environ.get(GIT_SHA_ENV) or UNKNOWN_SHA, version=__version__)
