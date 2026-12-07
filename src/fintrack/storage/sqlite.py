"""SQLite connection, schema and port implementations."""

import sqlite3
from decimal import Decimal

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
    id       INTEGER PRIMARY KEY,
    name     TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3)
);
CREATE TABLE IF NOT EXISTS category (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS "transaction" (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES account (id),
    category_id INTEGER NOT NULL REFERENCES category (id),
    amount      TEXT    NOT NULL,  -- Decimal stored as text to avoid float rounding
    date        TEXT    NOT NULL,  -- ISO 8601 date
    note        TEXT    NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS budget (
    id           INTEGER PRIMARY KEY,
    category_id  INTEGER NOT NULL REFERENCES category (id),
    month        TEXT    NOT NULL,  -- YYYY-MM
    limit_amount TEXT    NOT NULL,
    currency     TEXT    NOT NULL CHECK (length(currency) = 3),
    UNIQUE (category_id, month)
);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


class SqliteHealthProbe:
    """Implements ``fintrack.domain.ports.HealthProbe``."""

    def __init__(self, path: str) -> None:
        self._path = path

    def ping(self) -> bool:
        try:
            conn = connect(self._path)
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return False
        return True


class SqliteSpendingReader:
    """Implements ``fintrack.domain.ports.SpendingReader``."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def total_spent(self, category_id: int, month: str, currency: str) -> Decimal:
        rows = self._conn.execute(
            'SELECT t.amount FROM "transaction" AS t '
            "JOIN account AS a ON a.id = t.account_id "
            "WHERE t.category_id = ? AND substr(t.date, 1, 7) = ? AND a.currency = ?",
            (category_id, month, currency),
        ).fetchall()
        return sum((Decimal(amount) for (amount,) in rows), start=Decimal(0))
