"""Composition root: wires storage implementations into the API.

This is the only module allowed to import both ``fintrack.api`` and ``fintrack.storage``.
Run with: ``uvicorn fintrack.main:app --reload``.

Stage B (spec.md): SQLite backs every port. The database is opened and verified with
``SELECT 1`` at import time, so a broken ``FINTRACK_DB_PATH`` stops the process at startup.
"""

import os

from fintrack.api.app import create_app
from fintrack.logs import configure_logging
from fintrack.storage.sqlite import SqliteDatabase

DB_PATH = os.environ.get("FINTRACK_DB_PATH", "fintrack.db")

configure_logging()

db = SqliteDatabase.open(DB_PATH)
app = create_app(health_probe=db, uow_factory=db.unit_of_work)
