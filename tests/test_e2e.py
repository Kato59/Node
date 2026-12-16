"""E2E: a real ``uvicorn`` process on a temporary SQLite file, driven over HTTP by ``httpx``.

The session fixture starts ``uvicorn fintrack.main:app`` exactly as in production (the only
difference is ``FINTRACK_DB_PATH``), waits for ``GET /health == 200`` and stops the process
gracefully afterwards. Tests share one server, so each uses its own ``X-Actor-Id``.
"""

import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.e2e

STARTUP_TIMEOUT_S = 20.0
E2E_SHA = "e2e0000000000000000000000000000000000000"  # what the image gets from --build-arg
SMOKE = Path(__file__).resolve().parents[1] / "scripts" / "smoke_stage.py"
SHUTDOWN_TIMEOUT_S = 10.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Graceful shutdown: CTRL_BREAK on Windows (uvicorn handles SIGBREAK), SIGTERM elsewhere."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        process.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        process.terminate()
    try:
        process.wait(timeout=SHUTDOWN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _wait_healthy(process: subprocess.Popen[bytes], base_url: str, log: Path) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"uvicorn exited with {process.returncode}:\n{log.read_text('utf-8')}")
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    pytest.fail(f"uvicorn did not become healthy in {STARTUP_TIMEOUT_S}s")


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    workdir = tmp_path_factory.mktemp("e2e")
    db_path = workdir / "fintrack.db"
    log = workdir / "uvicorn.log"
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "FINTRACK_DB_PATH": str(db_path), "GIT_SHA": E2E_SHA}
    flags = 0
    if sys.platform == "win32":  # narrowed by mypy, so `mypy --strict` also passes on Linux
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
    cmd = [sys.executable, "-m", "uvicorn", "fintrack.main:app", "--host", "127.0.0.1"]

    with log.open("wb") as out:
        process = subprocess.Popen(
            [*cmd, "--port", str(port)],
            env=env,
            cwd=workdir,
            stdout=out,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        try:
            _wait_healthy(process, base_url, log)
            assert db_path.exists(), "the DB file is created at startup"
            yield base_url
        finally:
            _stop(process)


@pytest.fixture
def actor() -> str:
    """A fresh actor per test: the server (and its DB) is shared across the session."""
    return f"e2e-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def api(server: str, actor: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, headers={"X-Actor-Id": actor}, timeout=5.0) as client:
        yield client


def test_health(api: httpx.Client) -> None:
    response = api.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_version_is_public_and_reports_build_sha(server: str) -> None:
    response = httpx.get(f"{server}/version", timeout=5.0)  # no X-Actor-Id

    assert response.status_code == 200
    assert response.json()["sha"] == E2E_SHA


@pytest.mark.parametrize(("sha", "code"), [(E2E_SHA, 0), ("0" * 40, 1)])
def test_cd_smoke_check_against_live_server(server: str, sha: str, code: int) -> None:
    """``scripts/smoke_stage.py`` as CD runs it: passes only for the deployed SHA."""
    result = subprocess.run(
        [sys.executable, str(SMOKE), server, sha, "--timeout", "0", "--interval", "0"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == code, result.stdout + result.stderr


def test_full_business_scenario(api: httpx.Client, server: str) -> None:
    # account → category → budget
    account = api.post("/accounts", json={"name": "Main", "currency": "UAH"})
    assert account.status_code == 201
    account_id = account.json()["id"]
    category = api.post("/categories", json={"name": "Food"})
    assert category.status_code == 201
    category_id = category.json()["id"]
    budget = api.put(
        f"/budgets/{category_id}/2026-12", json={"limit_amount": "100", "currency": "UAH"}
    )
    assert budget.status_code == 200

    # transaction with Idempotency-Key, within the budget (exactly at the limit is not over)
    body = {
        "account_id": account_id,
        "category_id": category_id,
        "amount": "100",
        "date": "2026-12-08",
    }
    first = api.post("/transactions", json=body, headers={"Idempotency-Key": "k1"})
    assert first.status_code == 201
    assert first.json()["budget_status"]["spent"] == "100"
    assert first.json()["budget_status"]["over_budget"] is False

    # retry with the same key and body → same response, no duplicate
    retry = api.post("/transactions", json=body, headers={"Idempotency-Key": "k1"})
    assert retry.status_code == 201
    assert retry.json() == first.json()
    assert len(api.get("/transactions").json()) == 1

    # same key, different body → 422
    other = {**body, "amount": "1"}
    reused = api.post("/transactions", json=other, headers={"Idempotency-Key": "k1"})
    assert reused.status_code == 422

    # second transaction exceeds the budget: a signal, not a block
    over = api.post(
        "/transactions", json={**body, "amount": "0.01"}, headers={"Idempotency-Key": "k2"}
    )
    assert over.status_code == 201
    assert over.json()["budget_status"] == {
        "category_id": category_id,
        "month": "2026-12",
        "currency": "UAH",
        "limit_amount": "100",
        "spent": "100.01",
        "remaining": "-0.01",
        "over_budget": True,
    }
    status = api.get(f"/budgets/{category_id}/2026-12/status").json()
    assert status["over_budget"] is True

    # deleting it brings spending back to the limit → over_budget clears
    deleted = api.delete(f"/transactions/{over.json()['transaction']['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["budget_status"]["over_budget"] is False

    # X-Actor-Id isolation: another actor sees nothing and gets 404 on alice's resources
    with httpx.Client(base_url=server, headers={"X-Actor-Id": "intruder"}) as intruder:
        assert intruder.get(f"/accounts/{account_id}").status_code == 404
        assert intruder.get("/transactions").json() == []
        assert intruder.get(f"/budgets/{category_id}/2026-12/status").status_code == 404

    # X-Business-Process-Id: echoed when given, generated otherwise
    traced = api.get("/accounts", headers={"X-Business-Process-Id": "bp-e2e-1"})
    assert traced.headers["X-Business-Process-Id"] == "bp-e2e-1"
    assert api.get("/accounts").headers["X-Business-Process-Id"]


def test_error_contract_over_http(api: httpx.Client, server: str) -> None:
    missing_actor = httpx.get(f"{server}/accounts")
    assert missing_actor.status_code == 401
    assert missing_actor.json()["error"]["bp_id"] == missing_actor.headers["X-Business-Process-Id"]

    tx = {"account_id": 1, "category_id": 1, "amount": "1", "date": "2026-12-08"}
    no_key = api.post("/transactions", json=tx)
    assert no_key.status_code == 400

    assert api.get("/accounts/999999").status_code == 404
    assert api.post("/categories", json={"name": "Dup"}).status_code == 201
    assert api.post("/categories", json={"name": "Dup"}).status_code == 409
