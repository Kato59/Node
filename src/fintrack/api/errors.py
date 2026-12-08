"""The single global error handler: domain/HTTP/validation errors → one JSON format.

Body: ``{"error": {"code", "message", "bp_id"}}``. Routes and services never catch
exceptions to build responses; they raise, and the handlers here translate.
Unexpected exceptions are turned into ``500`` by ``ContextMiddleware`` (see there why).
"""

import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from fintrack.context import current_bp_id
from fintrack.domain.errors import (
    ConflictError,
    DomainError,
    IdempotencyKeyReusedError,
    NotFoundError,
    StorageUnavailableError,
    ValidationError,
)

logger = logging.getLogger(__name__)

DOMAIN_STATUS: dict[type[DomainError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ConflictError: status.HTTP_409_CONFLICT,
    ValidationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    IdempotencyKeyReusedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    StorageUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
}

_HTTP_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    404: "not_found",
    405: "method_not_allowed",
    422: "validation_error",
    500: "internal_error",
}

RETRY_AFTER_SECONDS = "1"


def error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "bp_id": current_bp_id()}}
    return JSONResponse(body, status_code=status_code, headers=headers)


def _status_for(exc: DomainError) -> int:
    for cls in type(exc).__mro__:
        if cls in DOMAIN_STATUS:
            return DOMAIN_STATUS[cls]
    return status.HTTP_500_INTERNAL_SERVER_ERROR


async def _domain_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    status_code = _status_for(exc)
    logger.warning("domain error", extra={"code": exc.code, "status_code": status_code})
    headers = (
        {"Retry-After": RETRY_AFTER_SECONDS} if isinstance(exc, StorageUnavailableError) else None
    )
    return error_response(status_code, exc.code, exc.message, headers)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    message = "; ".join(
        f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
    )
    logger.warning("request validation failed", extra={"status_code": 422, "detail": message})
    return error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, "validation_error", message)


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    logger.warning("http error", extra={"code": code, "status_code": exc.status_code})
    return error_response(exc.status_code, code, str(exc.detail), exc.headers)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
