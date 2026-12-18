"""Connection factory, store and transaction (the unit of work)."""

import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from fintrack_store._retry import RetryPolicy, with_retries

type ConnectionFactory = Callable[[], sqlite3.Connection]
"""Opens a new, configured connection (``row_factory = sqlite3.Row``, autocommit off:
``isolation_level=None``, the transaction issues ``BEGIN`` itself)."""

type Clock = Callable[[], float]
"""Monotonic seconds, e.g. ``time.perf_counter``."""


@dataclass(frozen=True, slots=True)
class SqliteConnector:
    """``ConnectionFactory`` for a SQLite file.

    ``__call__`` is the runtime factory: ``mode=rw``, so a database file that disappears
    while the application runs fails requests instead of silently starting an empty one.
    ``bootstrap`` may create the file and is meant for startup only.
    """

    path: str
    busy_timeout: float = 0.5
    foreign_keys: bool = True

    def __call__(self) -> sqlite3.Connection:
        target, uri = self.path, False
        if self.path != ":memory:" and not self.path.startswith("file:"):
            target, uri = f"{Path(self.path).absolute().as_uri()}?mode=rw", True
        return self._configure(target, uri)

    def bootstrap(self) -> sqlite3.Connection:
        return self._configure(self.path, False)

    def _configure(self, target: str, uri: bool) -> sqlite3.Connection:
        conn = sqlite3.connect(target, timeout=self.busy_timeout, isolation_level=None, uri=uri)
        conn.row_factory = sqlite3.Row
        if self.foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON")
        return conn


class Transaction:
    """One unit of work: a connection of its own, ``BEGIN`` … ``COMMIT``.

    A writing transaction starts with ``BEGIN IMMEDIATE``: it takes SQLite's single write
    lock up front, so concurrent writers wait (and retry) at ``BEGIN``, never mid-way.
    A ``read_only`` one starts with ``BEGIN DEFERRED`` on a ``query_only`` connection: in WAL
    mode it reads a consistent snapshot without the write lock, so it neither waits for
    writers nor blocks them, and any write inside it fails.

    Commits on a clean exit, rolls back on an exception; the connection is closed either way.
    Every statement goes through the retry policy and is logged as ``db op``.
    """

    def __init__(
        self,
        connect: ConnectionFactory,
        *,
        retry: RetryPolicy,
        clock: Clock,
        logger: logging.Logger,
        read_only: bool = False,
    ) -> None:
        self._connect = connect
        self._retry = retry
        self._clock = clock
        self._logger = logger
        self._read_only = read_only
        self._conn: sqlite3.Connection | None = None

    @property
    def read_only(self) -> bool:
        return self._read_only

    def __enter__(self) -> Self:
        self._conn = with_retries("connect", self._connect, self._retry, self._logger)
        try:
            if self._read_only:
                self._conn.execute("PRAGMA query_only = ON")
                self.run("begin", "BEGIN DEFERRED")
            else:
                self.run("begin", "BEGIN IMMEDIATE")
        except BaseException:
            self._close()
            raise
        return self

    def run(self, op: str, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        """Execute one statement inside the transaction; ``op`` labels it in logs."""
        conn = self._conn
        if conn is None:
            raise RuntimeError("Transaction is not active")
        started = self._clock()
        rows = with_retries(
            op, lambda: conn.execute(sql, params).fetchall(), self._retry, self._logger
        )
        self._logger.debug(
            "db op",
            extra={
                "op": op,
                "rows": len(rows),
                "duration_ms": round((self._clock() - started) * 1000, 2),
            },
        )
        return rows

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None:
                self.run("commit", "COMMIT")
            else:
                self._rollback(exc_type.__name__)
        except BaseException:
            self._rollback("commit failed")
            raise
        finally:
            self._close()

    def _rollback(self, reason: str) -> None:
        conn = self._conn
        if conn is None or not conn.in_transaction:
            return
        try:
            conn.rollback()
            self._logger.info("db rollback", extra={"reason": reason})
        except sqlite3.Error:  # closing the connection discards the transaction anyway
            self._logger.exception("db rollback failed", extra={"reason": reason})

    def _close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


class Store:
    """Entry point of the library: holds the injected dependencies, hands out transactions."""

    def __init__(
        self,
        connect: ConnectionFactory,
        *,
        retry: RetryPolicy,
        clock: Clock,
        logger: logging.Logger,
    ) -> None:
        self._connect = connect
        self._retry = retry
        self._clock = clock
        self._logger = logger

    def transaction(self, *, read_only: bool = False) -> Transaction:
        """A new unit of work; use it as a context manager. ``read_only=True``: no write lock
        (``BEGIN DEFERRED`` on a ``query_only`` connection), writes inside it fail."""
        return Transaction(
            self._connect,
            retry=self._retry,
            clock=self._clock,
            logger=self._logger,
            read_only=read_only,
        )

    def connect(self) -> sqlite3.Connection:
        """A raw connection from the factory, for maintenance scripts (caller closes it)."""
        return self._connect()

    def ping(self) -> bool:
        """``SELECT 1`` on a fresh connection: is the database reachable?"""
        try:
            conn = self._connect()
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            self._logger.warning("db ping failed")
            return False
        return True
