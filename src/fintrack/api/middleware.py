"""Root ASGI middleware: binds ``bp_id``/``actor_id`` to the request and is the last-resort 500.

It runs inside Starlette's ``ServerErrorMiddleware`` but outside the exception handlers,
so an unexpected exception reaches it while ``bp_id`` is still bound: it is logged with
``bp_id`` and answered in the common error format, with ``X-Business-Process-Id`` set.
"""

import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fintrack.api.errors import error_response
from fintrack.context import request_context

logger = logging.getLogger(__name__)

BP_ID_HEADER = "X-Business-Process-Id"
ACTOR_ID_HEADER = "X-Actor-Id"

# Paths that serve infrastructure, not business processes: no actor required.
PUBLIC_PATHS = frozenset(
    {"/health", "/version", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
)

# Restrictive on purpose: the values end up in logs and response headers.
_SAFE_ID = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")


def _safe(value: str | None) -> str | None:
    return value if value is not None and _SAFE_ID.fullmatch(value) else None


class ContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        bp_id = _safe(headers.get(BP_ID_HEADER)) or str(uuid.uuid4())
        actor_id = _safe(headers.get(ACTOR_ID_HEADER))
        path: str = scope["path"]
        response_started = False
        status_code = 500

        async def send_with_bp_id(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)[BP_ID_HEADER] = bp_id
            await send(message)

        with request_context(bp_id, actor_id):
            started = time.perf_counter()
            logger.info("request started", extra={"method": scope["method"], "path": path})
            try:
                if actor_id is None and path not in PUBLIC_PATHS:
                    response = error_response(
                        401, "unauthorized", f"{ACTOR_ID_HEADER} header is required"
                    )
                    await response(scope, receive, send_with_bp_id)
                else:
                    await self.app(scope, receive, send_with_bp_id)
            except Exception:
                logger.exception("unhandled error")
                if response_started:
                    raise
                await error_response(500, "internal_error", "Internal server error")(
                    scope, receive, send_with_bp_id
                )
            logger.info(
                "request finished",
                extra={
                    "method": scope["method"],
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
