"""Composition root: wires storage implementations into the API.

This is the only module allowed to import both ``fintrack.api`` and ``fintrack.storage``.
Run with: ``uvicorn fintrack.main:app --reload``.

Stage A (spec.md): the in-memory store backs every port; data lives for the process
lifetime. Stage B replaces it with SQLite here, without touching api/domain.
"""

from fintrack.api.app import create_app
from fintrack.logs import configure_logging
from fintrack.storage.memory import InMemoryStore

configure_logging()

store = InMemoryStore()
app = create_app(health_probe=store, uow_factory=store.unit_of_work)
