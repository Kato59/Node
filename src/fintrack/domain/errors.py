"""Domain exceptions. The API layer maps them to HTTP in one global handler."""


class DomainError(Exception):
    """Base class; ``code`` is a stable machine-readable identifier."""

    code = "domain_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    """Entity does not exist or belongs to another actor (indistinguishable on purpose)."""

    code = "not_found"


class ConflictError(DomainError):
    code = "conflict"


class ValidationError(DomainError, ValueError):
    """Business-rule violation in input data. Also a ``ValueError`` for entity invariants."""

    code = "validation_error"


class IdempotencyKeyReusedError(DomainError):
    """The same ``Idempotency-Key`` was sent with a different request body."""

    code = "idempotency_key_reused"


class StorageUnavailableError(DomainError):
    """Storage failed after retries; the client may retry later."""

    code = "storage_unavailable"
