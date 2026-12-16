"""Smoke tests: the skeleton is importable and wired end-to-end."""

import importlib

import pytest
from fastapi.testclient import TestClient

import fintrack
from fintrack.api.app import create_app
from fintrack.storage.memory import InMemoryStore
from fintrack.storage.sqlite import SqliteDatabase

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
            health_probe=SqliteDatabase(":memory:"), uow_factory=InMemoryStore().unit_of_work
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


def _client() -> TestClient:
    return TestClient(
        create_app(
            health_probe=SqliteDatabase(":memory:"), uow_factory=InMemoryStore().unit_of_work
        )
    )


def test_version_defaults_to_unknown_sha_without_actor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_SHA", raising=False)

    response = _client().get("/version")  # no X-Actor-Id: public like /health

    assert response.status_code == 200
    assert response.json() == {"sha": "unknown", "version": fintrack.__version__}


def test_version_treats_empty_sha_as_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_SHA", "")  # e.g. `docker build` with an empty --build-arg

    assert _client().get("/version").json()["sha"] == "unknown"


def test_version_reports_git_sha_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    sha = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("GIT_SHA", sha)

    response = _client().get("/version")

    assert response.status_code == 200
    assert response.json() == {"sha": sha, "version": fintrack.__version__}
    assert "X-Business-Process-Id" in response.headers
