"""Retry policy for transient SQLite errors, and the mapping of ``sqlite3`` errors."""

import logging
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from fintrack_store._errors import IntegrityViolationError, StoreUnavailableError

_TRANSIENT = ("locked", "busy")


@dataclass(frozen=True)
class RetryPolicy:
    """Backoff between attempts on transient errors: ``len(delays)`` retries after the first
    try. ``sleep`` is injectable so tests (and callers) control time."""

    delays: Sequence[float] = (0.05, 0.1, 0.2)
    sleep: Callable[[float], None] = field(default=time.sleep)


def with_retries[T](
    op: str, action: Callable[[], T], policy: RetryPolicy, logger: logging.Logger
) -> T:
    """Run ``action``; retry transient errors, map the rest to store errors."""
    for attempt, delay in enumerate((*policy.delays, None), start=1):
        try:
            return action()
        except sqlite3.IntegrityError as exc:
            logger.warning("db integrity error", extra={"op": op, "error": str(exc)})
            raise IntegrityViolationError(str(exc), unique="UNIQUE" in str(exc)) from exc
        except sqlite3.OperationalError as exc:
            transient = any(word in str(exc).lower() for word in _TRANSIENT)
            if transient and delay is not None:
                logger.warning(
                    "db busy, retrying",
                    extra={"op": op, "attempt": attempt, "delay_ms": int(delay * 1000)},
                )
                policy.sleep(delay)
                continue
            logger.error("db unavailable", extra={"op": op, "attempt": attempt, "error": str(exc)})
            raise StoreUnavailableError(str(exc)) from exc
        except sqlite3.Error as exc:
            logger.error("db error", extra={"op": op, "error": str(exc)})
            raise StoreUnavailableError(str(exc)) from exc
    raise AssertionError("unreachable")
