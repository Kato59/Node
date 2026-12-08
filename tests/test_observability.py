"""Request context middleware, bp_id-bound JSON logging and the global error handler."""

import logging
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from fintrack.api.app import create_app
from fintrack.context import current_actor_id, current_bp_id, request_context
from fintrack.domain.errors import (
    ConflictError,
    DomainError,
    IdempotencyKeyReusedError,
    NotFoundError,
    StorageUnavailableError,
    ValidationError,
)
from fintrack.storage.memory import InMemoryStore
from tests.conftest import LogLines

ACTOR = {"X-Actor-Id": "alice"}


class _UpProbe:
    def ping(self) -> bool:
        return True


class _Body(BaseModel):
    amount: int = Field(gt=0)


def _app() -> FastAPI:
    app = create_app(health_probe=_UpProbe(), uow_factory=InMemoryStore().unit_of_work)
    domain_logger = logging.getLogger("fintrack.domain.fake")
    storage_logger = logging.getLogger("fintrack.storage.fake")

    @app.get("/echo")
    def echo() -> dict[str, str | None]:
        domain_logger.info("domain step")
        storage_logger.debug("storage op", extra={"result": "ok"})
        return {"bp_id": current_bp_id(), "actor_id": current_actor_id()}

    @app.get("/raise/{kind}")
    def raise_(kind: str) -> None:
        errors: dict[str, Exception] = {
            "not_found": NotFoundError("no such thing"),
            "conflict": ConflictError("already exists"),
            "validation": ValidationError("bad value"),
            "idempotency": IdempotencyKeyReusedError("key reused"),
            "storage": StorageUnavailableError("db down"),
            "bad_request": HTTPException(400, "missing header"),
            "unexpected": RuntimeError("secret internals"),
        }
        raise errors[kind]

    @app.post("/body")
    def body(payload: _Body) -> _Body:
        return payload

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(_app())


def test_bp_id_generated_and_returned(client: TestClient) -> None:
    response = client.get("/echo", headers=ACTOR)

    bp_id = response.headers["X-Business-Process-Id"]
    assert uuid.UUID(bp_id).version == 4
    assert response.json() == {"bp_id": bp_id, "actor_id": "alice"}


def test_bp_id_taken_from_header(client: TestClient) -> None:
    response = client.get("/echo", headers={**ACTOR, "X-Business-Process-Id": "bp-42"})

    assert response.headers["X-Business-Process-Id"] == "bp-42"
    assert response.json()["bp_id"] == "bp-42"


def test_unsafe_bp_id_replaced(client: TestClient) -> None:
    response = client.get("/echo", headers={**ACTOR, "X-Business-Process-Id": "x\ty"})

    assert response.headers["X-Business-Process-Id"] != "x\ty"


@pytest.mark.parametrize("headers", [{}, {"X-Actor-Id": ""}, {"X-Actor-Id": "a b"}])
def test_missing_or_invalid_actor_is_401(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get("/echo", headers=headers)

    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "unauthorized"
    assert error["bp_id"] == response.headers["X-Business-Process-Id"]


def test_health_does_not_require_actor(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


def test_context_is_reset_after_request() -> None:
    with request_context("bp", "actor"):
        assert current_bp_id() == "bp"
    assert current_bp_id() is None
    assert current_actor_id() is None


@pytest.mark.parametrize(
    ("kind", "status_code", "code"),
    [
        ("not_found", 404, "not_found"),
        ("conflict", 409, "conflict"),
        ("validation", 422, "validation_error"),
        ("idempotency", 422, "idempotency_key_reused"),
        ("storage", 503, "storage_unavailable"),
        ("bad_request", 400, "bad_request"),
        ("unexpected", 500, "internal_error"),
    ],
)
def test_errors_mapped_to_common_format(
    client: TestClient, kind: str, status_code: int, code: str
) -> None:
    response = client.get(f"/raise/{kind}", headers=ACTOR)

    assert response.status_code == status_code
    assert response.json() == {
        "error": {
            "code": code,
            "message": response.json()["error"]["message"],
            "bp_id": response.headers["X-Business-Process-Id"],
        }
    }


def test_storage_unavailable_sets_retry_after(client: TestClient) -> None:
    assert client.get("/raise/storage", headers=ACTOR).headers["Retry-After"] == "1"


def test_unexpected_error_hides_internals_but_logs_them(
    client: TestClient, log_lines: LogLines
) -> None:
    response = client.get("/raise/unexpected", headers=ACTOR)

    assert "secret internals" not in response.text
    [logged] = [line for line in log_lines() if line["msg"] == "unhandled error"]
    assert logged["bp_id"] == response.headers["X-Business-Process-Id"]
    assert "secret internals" in logged["exc_info"]


def test_request_validation_is_422(client: TestClient) -> None:
    response = client.post("/body", json={"amount": 0}, headers=ACTOR)

    assert response.status_code == 422
    assert "amount" in response.json()["error"]["message"]


def test_unknown_route_is_404_in_common_format(client: TestClient) -> None:
    response = client.get("/nope", headers=ACTOR)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_every_log_line_carries_bp_id(client: TestClient, log_lines: LogLines) -> None:
    response = client.get("/echo", headers={**ACTOR, "X-Business-Process-Id": "bp-log"})

    lines = log_lines()
    assert {line["logger"] for line in lines} >= {
        "fintrack.api.middleware",
        "fintrack.domain.fake",
        "fintrack.storage.fake",
    }
    assert all(line["bp_id"] == "bp-log" for line in lines)
    assert all(line["actor_id"] == "alice" for line in lines)
    assert response.headers["X-Business-Process-Id"] == "bp-log"
    assert next(line for line in lines if line["msg"] == "storage op")["result"] == "ok"


def test_domain_error_is_not_a_bare_exception() -> None:
    assert issubclass(ValidationError, ValueError)
    assert issubclass(NotFoundError, DomainError)
