"""JSON logging bound to the business-process context.

``ContextFilter`` sits on the handler, so it enriches records from every ``fintrack.*``
logger (api, domain, storage) without any code passing ``bp_id`` around.
"""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import IO, Any

from fintrack.context import current_actor_id, current_bp_id

LOGGER_NAME = "fintrack"

# Attributes every LogRecord has; anything else came from ``extra=`` and is emitted as a field.
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class ContextFilter(logging.Filter):
    """Attaches ``bp_id`` and ``actor_id`` from the current context to each record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.bp_id = current_bp_id()
        record.actor_id = current_actor_id()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line; non-JSON values (``Decimal``, ``date``) are stringified."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "bp_id": getattr(record, "bp_id", None),
            "actor_id": getattr(record, "actor_id", None),
        }
        payload.update(
            (key, value)
            for key, value in vars(record).items()
            if key not in _STANDARD_ATTRS and key not in payload
        )
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO, stream: IO[str] | None = None) -> logging.Handler:
    """(Re)configure the ``fintrack`` logger tree with a single JSON handler."""
    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.addFilter(ContextFilter())
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger(LOGGER_NAME)
    for old in list(logger.handlers):
        logger.removeHandler(old)
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return handler
