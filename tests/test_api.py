"""HTTP API on the in-memory store (spec.md, stage A): every endpoint, isolation, idempotency."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fintrack.api.app import create_app
from fintrack.main import build_database
from fintrack.storage.memory import InMemoryStore
from fintrack.storage.sqlite import SqliteDatabase
from tests.conftest import LogLines

ALICE = {"X-Actor-Id": "alice"}
BOB = {"X-Actor-Id": "bob"}
AARON = {"X-Actor-Id": "aaron"}  # sorts before "alice"


@pytest.fixture(params=["memory", "sqlite"])
def client(request: pytest.FixtureRequest, tmp_path: Path) -> TestClient:
    """Every API scenario runs against both stage A (memory) and stage B (SQLite) storage."""
    store: InMemoryStore | SqliteDatabase = (
        InMemoryStore() if request.param == "memory" else build_database(str(tmp_path / "t.db"))
    )
    return TestClient(create_app(health_probe=store, uow_factory=store.unit_of_work))


def _post(client: TestClient, url: str, body: dict[str, Any], **headers: str) -> dict[str, Any]:
    response = client.post(url, json=body, headers={**ALICE, **headers})
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def _tx(
    client: TestClient, key: str, amount: str, account: int = 1, category: int = 1, **extra: str
) -> Any:
    body = {"account_id": account, "category_id": category, "amount": amount, "date": "2026-12-08"}
    return client.post(
        "/transactions", json={**body, **extra}, headers={**ALICE, "Idempotency-Key": key}
    )


@pytest.fixture
def seeded(client: TestClient) -> TestClient:
    """alice: account 1 (UAH), account 2 (USD), category 1 Food, budget 100 UAH for 2026-12."""
    _post(client, "/accounts", {"name": "Main", "currency": "UAH"})
    _post(client, "/accounts", {"name": "Travel", "currency": "USD"})
    _post(client, "/categories", {"name": "Food"})
    response = client.put(
        "/budgets/1/2026-12", json={"limit_amount": "100", "currency": "UAH"}, headers=ALICE
    )
    assert response.status_code == 200
    return client


# --- Accounts & categories --------------------------------------------------------------
def test_accounts_crud(client: TestClient) -> None:
    created = _post(client, "/accounts", {"name": " Main ", "currency": "UAH"})

    assert created == {"id": 1, "name": "Main", "currency": "UAH"}
    assert client.get("/accounts", headers=ALICE).json() == [created]
    assert client.get("/accounts/1", headers=ALICE).json() == created


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Main", "currency": "uah"},
        {"name": "", "currency": "UAH"},
        {"name": "Main"},
        {"name": "Main", "currency": "UAH", "extra": 1},
    ],
)
def test_account_validation(client: TestClient, body: dict[str, Any]) -> None:
    response = client.post("/accounts", json=body, headers=ALICE)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_categories(client: TestClient) -> None:
    food = _post(client, "/categories", {"name": "Food"})

    duplicate = client.post("/categories", json={"name": "Food"}, headers=ALICE)

    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"
    assert client.get("/categories", headers=ALICE).json() == [food]


# --- Transactions & budget signal -------------------------------------------------------
def test_transaction_signals_over_budget_without_blocking(seeded: TestClient) -> None:
    first = _tx(seeded, "k1", "60.00", note="lunch")
    second = _tx(seeded, "k2", "50")

    assert first.status_code == 201
    assert first.json()["transaction"] == {
        "id": 1,
        "account_id": 1,
        "category_id": 1,
        "amount": "60.00",
        "date": "2026-12-08",
        "note": "lunch",
    }
    assert first.json()["budget_status"]["over_budget"] is False
    assert second.status_code == 201
    assert second.json()["budget_status"] == {
        "category_id": 1,
        "month": "2026-12",
        "currency": "UAH",
        "limit_amount": "100",
        "spent": "110.00",
        "remaining": "-10.00",
        "over_budget": True,
    }


def test_spent_counts_only_budget_currency(seeded: TestClient) -> None:
    _tx(seeded, "usd", "500", account=2)

    status = seeded.get("/budgets/1/2026-12/status", headers=ALICE).json()

    assert status["spent"] == "0"
    assert status["over_budget"] is False


def test_spent_counts_only_budget_category(seeded: TestClient) -> None:
    """Audit #1: same account, month and currency, other category — must not hit the budget."""
    _post(seeded, "/categories", {"name": "Fun"})
    _tx(seeded, "fun", "500", category=2)

    food = _tx(seeded, "food", "10").json()["budget_status"]
    status = seeded.get("/budgets/1/2026-12/status", headers=ALICE).json()

    assert (food["spent"], food["remaining"], food["over_budget"]) == ("10", "90", False)
    assert (status["spent"], status["remaining"], status["over_budget"]) == ("10", "90", False)


def test_transaction_without_budget_has_null_status(seeded: TestClient) -> None:
    _post(seeded, "/categories", {"name": "Fun"})

    response = _tx(seeded, "k", "10", category=2)

    assert response.json()["budget_status"] is None


def test_delete_transaction_recalculates_budget(seeded: TestClient) -> None:
    _tx(seeded, "k1", "60")
    over = _tx(seeded, "k2", "50").json()

    response = seeded.delete(f"/transactions/{over['transaction']['id']}", headers=ALICE)

    assert response.status_code == 200
    assert response.json()["budget_status"]["over_budget"] is False
    assert response.json()["budget_status"]["spent"] == "60"
    assert seeded.delete("/transactions/2", headers=ALICE).status_code == 404


def test_list_transactions_with_filters(seeded: TestClient) -> None:
    _post(seeded, "/categories", {"name": "Fun"})
    _tx(seeded, "a", "1")
    _tx(seeded, "b", "2", account=2, category=2)

    def ids(query: str) -> list[int]:
        return [tx["id"] for tx in seeded.get(f"/transactions{query}", headers=ALICE).json()]

    assert ids("") == [1, 2]
    assert ids("?account_id=2") == [2]
    assert ids("?category_id=1") == [1]
    assert ids("?month=2026-12") == [1, 2]
    assert ids("?month=2026-11") == []
    assert seeded.get("/transactions?month=2026-13", headers=ALICE).status_code == 422


def test_month_is_half_open_at_both_edges(seeded: TestClient) -> None:
    """Audit #2: the first day of the next month (and last of the previous) is not in 2026-12."""
    for key, amount, day in [
        ("nov-30", "1", "2026-11-30"),
        ("dec-01", "2", "2026-12-01"),
        ("dec-31", "4", "2026-12-31"),
        ("jan-01", "8", "2027-01-01"),
    ]:
        assert _tx(seeded, key, amount, date=day).status_code == 201

    status = seeded.get("/budgets/1/2026-12/status", headers=ALICE).json()
    december = seeded.get("/transactions?month=2026-12", headers=ALICE).json()

    assert (status["spent"], status["remaining"]) == ("6", "94")
    assert [tx["date"] for tx in december] == ["2026-12-01", "2026-12-31"]


@pytest.mark.parametrize(
    ("amount", "account", "status_code"),
    [("0", 1, 422), ("-5", 1, 422), ("abc", 1, 422), ("10", 99, 404)],
)
def test_transaction_rejections(
    seeded: TestClient, amount: str, account: int, status_code: int
) -> None:
    assert _tx(seeded, f"k-{amount}", amount, account=account).status_code == status_code


# --- Idempotency ------------------------------------------------------------------------
def test_idempotency_key_required(seeded: TestClient) -> None:
    body = {"account_id": 1, "category_id": 1, "amount": "1", "date": "2026-12-08"}

    response = seeded.post("/transactions", json=body, headers=ALICE)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"
    assert "Idempotency-Key" in response.json()["error"]["message"]


def test_idempotent_replay_returns_same_response(seeded: TestClient) -> None:
    first = _tx(seeded, "same", "60")
    _tx(seeded, "other", "70")  # changes the budget after the first call

    replay = _tx(seeded, "same", "60.0")

    assert replay.status_code == 201
    assert replay.json() == first.json()
    assert len(seeded.get("/transactions", headers=ALICE).json()) == 2


def test_idempotency_key_reused_with_other_body_is_422(seeded: TestClient) -> None:
    _tx(seeded, "same", "60")

    response = _tx(seeded, "same", "61")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"


def test_idempotency_mismatch_is_inequality_not_ordering(seeded: TestClient) -> None:
    """Both orders of the same two bodies: kills `!=` → `<`/`>` on the request hash."""
    _tx(seeded, "first", "60")
    _tx(seeded, "second", "61")

    assert _tx(seeded, "first", "61").status_code == 422
    assert _tx(seeded, "second", "60").status_code == 422


# --- Budgets ----------------------------------------------------------------------------
def test_budgets(seeded: TestClient) -> None:
    updated = seeded.put(
        "/budgets/1/2026-12", json={"limit_amount": "150", "currency": "UAH"}, headers=ALICE
    )
    seeded.put("/budgets/1/2027-01", json={"limit_amount": "10", "currency": "UAH"}, headers=ALICE)

    assert updated.json() == {
        "id": 1,
        "category_id": 1,
        "month": "2026-12",
        "limit_amount": "150",
        "currency": "UAH",
    }
    assert len(seeded.get("/budgets", headers=ALICE).json()) == 2
    assert seeded.get("/budgets?month=2026-12", headers=ALICE).json() == [updated.json()]
    assert seeded.get("/budgets/1/2026-12/status", headers=ALICE).json()["remaining"] == "150"


def test_budget_upsert_replaces_currency(seeded: TestClient) -> None:
    """Audit #3: re-setting a budget in another currency switches currency and spent with it."""
    _tx(seeded, "uah", "60")  # account 1, UAH
    _tx(seeded, "usd", "30", account=2)  # account 2, USD

    updated = seeded.put(
        "/budgets/1/2026-12", json={"limit_amount": "50", "currency": "USD"}, headers=ALICE
    )
    status = seeded.get("/budgets/1/2026-12/status", headers=ALICE).json()

    assert updated.json() == {
        "id": 1,
        "category_id": 1,
        "month": "2026-12",
        "limit_amount": "50",
        "currency": "USD",
    }
    assert seeded.get("/budgets", headers=ALICE).json() == [updated.json()]
    assert (status["currency"], status["spent"], status["remaining"]) == ("USD", "30", "20")


@pytest.mark.parametrize(
    ("url", "body", "status_code"),
    [
        ("/budgets/1/2026-13", {"limit_amount": "1", "currency": "UAH"}, 422),
        ("/budgets/1/2026-12", {"limit_amount": "-1", "currency": "UAH"}, 422),
        ("/budgets/9/2026-12", {"limit_amount": "1", "currency": "UAH"}, 404),
    ],
)
def test_budget_rejections(
    seeded: TestClient, url: str, body: dict[str, str], status_code: int
) -> None:
    assert seeded.put(url, json=body, headers=ALICE).status_code == status_code


def test_status_of_missing_budget_is_404(seeded: TestClient) -> None:
    assert seeded.get("/budgets/1/2027-05/status", headers=ALICE).status_code == 404


# --- Isolation by X-Actor-Id ------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("GET", "/accounts"),
        ("POST", "/accounts"),
        ("GET", "/categories"),
        ("GET", "/transactions"),
        ("POST", "/transactions"),
        ("DELETE", "/transactions/1"),
        ("GET", "/budgets"),
        ("PUT", "/budgets/1/2026-12"),
        ("GET", "/budgets/1/2026-12/status"),
    ],
)
def test_every_business_endpoint_requires_actor(seeded: TestClient, method: str, url: str) -> None:
    response = seeded.request(method, url, json={})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_foreign_resources_are_not_found(seeded: TestClient) -> None:
    _tx(seeded, "k", "10")
    tx_body = {"account_id": 1, "category_id": 1, "amount": "1", "date": "2026-12-08"}

    assert seeded.get("/accounts/1", headers=BOB).status_code == 404
    assert seeded.get("/accounts", headers=BOB).json() == []
    assert seeded.get("/categories", headers=BOB).json() == []
    assert seeded.get("/transactions", headers=BOB).json() == []
    assert seeded.get("/transactions?account_id=1", headers=BOB).status_code == 404
    assert seeded.get("/budgets", headers=BOB).json() == []
    assert seeded.get("/budgets/1/2026-12/status", headers=BOB).status_code == 404
    assert seeded.delete("/transactions/1", headers=BOB).status_code == 404
    assert (
        seeded.post(
            "/transactions", json=tx_body, headers={**BOB, "Idempotency-Key": "k"}
        ).status_code
        == 404
    )
    assert (
        seeded.put(
            "/budgets/1/2026-12", json={"limit_amount": "1", "currency": "UAH"}, headers=BOB
        ).status_code
        == 404
    )
    assert len(seeded.get("/transactions", headers=ALICE).json()) == 1


def test_owner_check_is_inequality_not_ordering(seeded: TestClient) -> None:
    """An intruder whose id sorts *before* the owner's: kills `!=` → `<` in the owner checks.

    ``"bob" > "alice"`` only rules out `!=` → `>`; ``"aaron" < "alice"`` rules out `<`.
    Each check is hit on its own: aaron owns an account, so only the category is foreign.
    """
    _tx(seeded, "k", "10")
    response = seeded.post("/accounts", json={"name": "Own", "currency": "UAH"}, headers=AARON)
    own_account = response.json()["id"]

    # _owned_account
    assert seeded.get("/accounts/1", headers=AARON).status_code == 404
    assert seeded.get("/transactions?account_id=1", headers=AARON).status_code == 404
    # _owned_category (aaron's own account, alice's category)
    assert seeded.get("/transactions?category_id=1", headers=AARON).status_code == 404
    assert seeded.get("/budgets/1/2026-12/status", headers=AARON).status_code == 404
    budget = {"limit_amount": "1", "currency": "UAH"}
    assert seeded.put("/budgets/1/2026-12", json=budget, headers=AARON).status_code == 404
    tx_body = {"account_id": own_account, "category_id": 1, "amount": "1", "date": "2026-12-08"}
    headers = {**AARON, "Idempotency-Key": "k"}
    assert seeded.post("/transactions", json=tx_body, headers=headers).status_code == 404
    # TransactionService.delete
    assert seeded.delete("/transactions/1", headers=AARON).status_code == 404

    assert len(seeded.get("/transactions", headers=ALICE).json()) == 1
    status = seeded.get("/budgets/1/2026-12/status", headers=ALICE).json()
    assert (status["limit_amount"], status["spent"]) == ("100", "10")


# --- Logging across layers --------------------------------------------------------------
def test_business_request_logs_carry_one_bp_id(seeded: TestClient, log_lines: LogLines) -> None:
    response = seeded.post(
        "/transactions",
        json={"account_id": 1, "category_id": 1, "amount": "150", "date": "2026-12-08"},
        headers={**ALICE, "Idempotency-Key": "k", "X-Business-Process-Id": "bp-tx-1"},
    )

    lines = log_lines()
    layers = {line["logger"].split(".")[1] for line in lines}
    assert layers == {"api", "domain", "storage"}
    assert {line["bp_id"] for line in lines} == {"bp-tx-1"}
    created = next(line for line in lines if line["msg"] == "transaction created")
    assert created["over_budget"] is True
    assert response.headers["X-Business-Process-Id"] == "bp-tx-1"
