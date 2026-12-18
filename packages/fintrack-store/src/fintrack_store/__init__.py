"""fintrack-store: SQLite unit of work with injected dependencies (ADR-0007).

The public contract is exactly the names in ``__all__``; ``fintrack_store._*`` modules are
implementation details and may change without notice. The library keeps no module-level
state: the connection factory, retry policy, clock and logger are constructor arguments
of ``Store``.
"""

from fintrack_store._errors import (
    IntegrityViolationError,
    StoreError,
    StoreStartupError,
    StoreUnavailableError,
)
from fintrack_store._migrations import (
    Migration,
    apply_migrations,
    load_migrations,
    run_script,
    split_statements,
)
from fintrack_store._retry import RetryPolicy
from fintrack_store._store import Clock, ConnectionFactory, SqliteConnector, Store, Transaction

__all__ = [
    "Clock",
    "ConnectionFactory",
    "IntegrityViolationError",
    "Migration",
    "RetryPolicy",
    "SqliteConnector",
    "Store",
    "StoreError",
    "StoreStartupError",
    "StoreUnavailableError",
    "Transaction",
    "apply_migrations",
    "load_migrations",
    "run_script",
    "split_statements",
]
__version__ = "0.1.0"
