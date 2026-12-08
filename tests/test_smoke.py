"""Smoke tests: the skeleton is importable and wired end-to-end."""

import importlib

import pytest
from fastapi.testclient import TestClient

from fintrack.api.app import create_app
from fintrack.storage.memory import InMemoryStore
from fintrack.storage.sqlite import SqliteHealthProbe

pytestmark = pytest.mark.smoke


class _DownProbe:
    def ping(self) -> bool:
        return False


@pytest.mark.parametrize(
    "module",
    ["fintrack", "fintrack.api", "fintrack.domain", "fintrack.storage", "fintrack.main"],
)
def test_package_imports(module: str) -> None:
    importlib.import_module(module)


def test_health_ok() -> None:
    client = TestClient(
        create_app(
            health_probe=SqliteHealthProbe(":memory:"), uow_factory=InMemoryStore().unit_of_work
        )
    )

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_unavailable_when_storage_down() -> None:
    client = TestClient(
        create_app(health_probe=_DownProbe(), uow_factory=InMemoryStore().unit_of_work)
    )

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
