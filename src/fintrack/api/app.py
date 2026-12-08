"""FastAPI application factory."""

from fastapi import FastAPI

from fintrack import __version__
from fintrack.api.errors import install_error_handlers
from fintrack.api.health import router as health_router
from fintrack.api.middleware import ContextMiddleware
from fintrack.api.routes import router as api_router
from fintrack.domain.ports import HealthProbe, UnitOfWorkFactory
from fintrack.domain.services import HealthService


def create_app(health_probe: HealthProbe, uow_factory: UnitOfWorkFactory) -> FastAPI:
    """Build the app around already-initialized resources (see ``fintrack.main``)."""
    app = FastAPI(title="FinTrack", version=__version__)
    app.state.health_service = HealthService(health_probe)
    app.state.uow_factory = uow_factory
    install_error_handlers(app)
    app.add_middleware(ContextMiddleware)
    app.include_router(health_router)
    app.include_router(api_router)
    return app
