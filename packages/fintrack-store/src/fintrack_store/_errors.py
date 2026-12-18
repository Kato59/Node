"""Errors of the store. Applications map them to their own (domain) errors."""


class StoreError(Exception):
    """Base class of every error raised by ``fintrack_store``."""


class StoreUnavailableError(StoreError):
    """The database cannot serve the request: transient errors outlived the retries, or a
    non-transient ``sqlite3`` error occurred (missing file, I/O error...)."""


class IntegrityViolationError(StoreError):
    """A constraint rejected the statement; ``unique`` tells UNIQUE/PRIMARY KEY apart from
    the rest (FOREIGN KEY, CHECK, NOT NULL)."""

    def __init__(self, message: str, *, unique: bool) -> None:
        super().__init__(message)
        self.unique = unique


class StoreStartupError(StoreError):
    """A migration set or SQL script is malformed (bad file name, duplicate version,
    incomplete statement)."""
