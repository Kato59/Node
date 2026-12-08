"""Per-request context: business-process ID and actor, carried by ``contextvars``.

Set once by the API middleware; read by the log filter and by API dependencies.
Nothing else needs ``bp_id`` passed as an argument. Framework-free on purpose.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_bp_id: ContextVar[str | None] = ContextVar("bp_id", default=None)
_actor_id: ContextVar[str | None] = ContextVar("actor_id", default=None)


def current_bp_id() -> str | None:
    return _bp_id.get()


def current_actor_id() -> str | None:
    return _actor_id.get()


@contextmanager
def request_context(bp_id: str, actor_id: str | None) -> Iterator[None]:
    """Bind ``bp_id``/``actor_id`` for the duration of a business process."""
    bp_token = _bp_id.set(bp_id)
    actor_token = _actor_id.set(actor_id)
    try:
        yield
    finally:
        _actor_id.reset(actor_token)
        _bp_id.reset(bp_token)
