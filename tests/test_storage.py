"""SQLite storage: schema matches the ER model and spending is aggregated per month."""

import sqlite3
from collections.abc import Iterator
from decimal import Decimal

import pytest

from fintrack.storage.sqlite import SqliteSpendingReader, connect, init_schema


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    connection = connect(":memory:")
    init_schema(connection)
    yield connection
    connection.close()


def test_schema_has_er_tables(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    assert {"account", "category", "transaction", "budget"} <= tables


def test_total_spent_sums_only_matching_month(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO account (id, name, currency) VALUES (1, 'Main', 'UAH')")
    conn.execute("INSERT INTO category (id, name) VALUES (1, 'Food')")
    conn.executemany(
        'INSERT INTO "transaction" (account_id, category_id, amount, date) VALUES (1, 1, ?, ?)',
        [("10.10", "2026-12-01"), ("0.20", "2026-12-31"), ("99.00", "2026-11-30")],
    )

    assert SqliteSpendingReader(conn).total_spent(1, "2026-12", "UAH") == Decimal("10.30")


def test_total_spent_ignores_other_currencies(conn: sqlite3.Connection) -> None:
    conn.executemany(
        "INSERT INTO account (id, name, currency) VALUES (?, ?, ?)",
        [(1, "Main", "UAH"), (2, "Travel", "USD")],
    )
    conn.execute("INSERT INTO category (id, name) VALUES (1, 'Food')")
    conn.executemany(
        'INSERT INTO "transaction" (account_id, category_id, amount, date) VALUES (?, 1, ?, ?)',
        [(1, "100.00", "2026-12-05"), (2, "7.00", "2026-12-05")],
    )
    reader = SqliteSpendingReader(conn)

    assert reader.total_spent(1, "2026-12", "UAH") == Decimal("100.00")
    assert reader.total_spent(1, "2026-12", "USD") == Decimal("7.00")
