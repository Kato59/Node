"""Operations CLI: database steps that are deliberately *not* part of startup.

Usage: ``python -m fintrack.ops {indexes|data|seed} [--db PATH]``

``--db`` defaults to ``$FINTRACK_DB_PATH`` (then ``fintrack.db``), as for the app. Each command
first opens the database exactly like the app does (pending DDL migrations included), then runs
its step. Every step is idempotent. On staging: ``fly ssh console -C "python -m fintrack.ops
indexes"`` by an operator — never from CI and never automatically on deploy.
"""

import argparse
import os
import sys
from collections.abc import Callable, Sequence

from fintrack.logs import configure_logging
from fintrack.main import build_database
from fintrack.storage.maintenance import apply_data_migrations, create_indexes, seed
from fintrack.storage.sqlite import SqliteDatabase, StorageStartupError

DB_PATH_ENV = "FINTRACK_DB_PATH"
DEFAULT_DB_PATH = "fintrack.db"


def _data(db: SqliteDatabase) -> None:
    apply_data_migrations(db)


COMMANDS: dict[str, tuple[str, Callable[[SqliteDatabase], None]]] = {
    "indexes": ("create indexes (CREATE INDEX IF NOT EXISTS)", create_indexes),
    "data": ("apply pending data migrations (data_migrations)", _data),
    "seed": ("insert demo data for actor 'demo' (idempotent)", seed),
}


def main(argv: Sequence[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", help=f"SQLite file (default: ${DB_PATH_ENV} or {DEFAULT_DB_PATH})")
    parser = argparse.ArgumentParser(
        prog="python -m fintrack.ops",
        description="Database steps kept out of startup: indexes, data migrations, seed.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (help_text, _) in COMMANDS.items():
        sub.add_parser(name, help=help_text, parents=[common])
    args = parser.parse_args(argv)

    configure_logging()
    path = args.db or os.environ.get(DB_PATH_ENV, DEFAULT_DB_PATH)
    try:
        db = build_database(path)
    except StorageStartupError as exc:
        print(f"fintrack.ops: {exc}", file=sys.stderr)
        return 1
    COMMANDS[args.command][1](db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
