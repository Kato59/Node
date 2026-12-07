"""FastAPI dependencies resolving domain services from application state."""

from fastapi import Request

from fintrack.domain.services import HealthService


def get_health_service(request: Request) -> HealthService:
    service = request.app.state.health_service
    if not isinstance(service, HealthService):
        raise RuntimeError("HealthService is not configured; use fintrack.api.app.create_app")
    return service
