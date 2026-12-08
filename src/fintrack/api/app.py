"""FastAPI application factory."""

from fastapi import FastAPI

from fintrack import __version__
from fintrack.api.errors import install_error_handlers
from fintrack.api.health import router as health_router
from fintrack.api.middleware import ContextMiddleware
from fintrack.domain.ports import HealthProbe
from fintrack.domain.services import HealthService


def create_app(health_probe: HealthProbe) -> FastAPI:
    app = FastAPI(title="FinTrack", version=__version__)
    app.state.health_service = HealthService(health_probe)
    install_error_handlers(app)
    app.add_middleware(ContextMiddleware)
    app.include_router(health_router)
    return app
