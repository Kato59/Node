"""Composition root: wires storage implementations into the API.

This is the only module allowed to import both ``fintrack.api`` and ``fintrack.storage``.
Run with: ``uvicorn fintrack.main:app --reload``.
"""

import os

from fintrack.api.app import create_app
from fintrack.logs import configure_logging
from fintrack.storage.sqlite import SqliteHealthProbe

DB_PATH = os.environ.get("FINTRACK_DB_PATH", "fintrack.db")

configure_logging()

app = create_app(health_probe=SqliteHealthProbe(DB_PATH))
