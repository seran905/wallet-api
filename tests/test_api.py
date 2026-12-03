from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from wallet_api.config import Settings
from wallet_api.main import create_app
from wallet_api.schemas import MAX_BALANCE_PAISE


@pytest.fixture
def settings(tmp_path):
    return Settings(database_path=tmp_path / "wallet.sqlite3", api_key=uuid4().hex)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), headers={"X-API-Key": settings.api_key}) as client:
        yield client


def post(client, route, payload=None, *, key=None):
    return client.post(route, json=payload, headers={"Idempotency-Key": key or uuid4().hex})


def account(client, amount=0):
    response = post(client, "/accounts")
    assert response.status_code == 201
    assert response.json()["balance_paise"] == 0
    account_id = response.json()["account_id"]
    if amount:
        response = post(client, f"/accounts/{account_id}/deposits", {"amount_paise": amount})
        assert response.status_code == 200
        assert response.json() == {"balance_paise": amount}
    return account_id


def transfer(client, source, destination, amount, *, key=None):
    return post(client, "/transfers", {
        "from_account_id": source,
        "to_account_id": destination,
        "amount_paise": amount,
    }, key=key)


def balance(client, account_id):
    response = client.get(f"/accounts/{account_id}/balance")
    assert response.status_code == 200
    return response.json()["balance_paise"]


def test_transfer_updates_both_balances(client):
    source, destination = account(client, 1000), account(client, 200)
    response = transfer(client, source, destination, 300)
    assert response.status_code == 204
    assert response.content == b""
    assert (balance(client, source), balance(client, destination)) == (700, 500)


def test_insufficient_funds_leaves_both_balances_unchanged(client):
    source, destination = account(client, 1000), account(client, 200)
    refused = transfer(client, source, destination, 1001)
    assert refused.status_code == 409
    assert refused.json()["error"] == "insufficient_funds"
    assert (balance(client, source), balance(client, destination)) == (1000, 200)


def test_credit_failure_rolls_back_debit(client):
    source, destination = account(client, 1), account(client, MAX_BALANCE_PAISE)
    refused = transfer(client, source, destination, 1)
    assert refused.status_code == 409
    assert refused.json()["error"] == "balance_limit"
    assert (balance(client, source), balance(client, destination)) == (1, MAX_BALANCE_PAISE)


@pytest.mark.parametrize("same_key,expected_statuses", [
    (False, [204, 409]),
    (True, [204, 204]),
])
def test_concurrent_transfers_conserve_money(settings, client, same_key, expected_statuses):
    source, destination = account(client, 1000), account(client, 200)
    start = Barrier(2, timeout=5)
    shared_key = uuid4().hex if same_key else None

    # Use two application instances with independent connections to one database.
    with TestClient(create_app(settings), headers=client.headers) as other_client:
        def attempt(api):
            start.wait()
            return transfer(api, source, destination, 700, key=shared_key).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, (client, other_client)))

    assert sorted(results) == expected_statuses
    assert (balance(client, source), balance(client, destination)) == (300, 900)


def test_replay_and_persistence_across_restart(settings):
    with TestClient(create_app(settings), headers={"X-API-Key": settings.api_key}) as first:
        created = post(first, "/accounts", key="create-001")
        assert created.status_code == 201
        account_id = created.json()["account_id"]
        deposit_path = f"/accounts/{account_id}/deposits"
        assert post(first, deposit_path, {"amount_paise": 150}, key="deposit-001").status_code == 200

    with TestClient(create_app(settings), headers={"X-API-Key": settings.api_key}) as restarted:
        replay = post(restarted, "/accounts", key="create-001")
        assert replay.status_code == 201
        assert replay.json() == created.json()
        assert balance(restarted, account_id) == 150
        assert post(restarted, deposit_path, {"amount_paise": 50}).status_code == 200
        replay = post(restarted, deposit_path, {"amount_paise": 150}, key="deposit-001")
        assert replay.status_code == 200
        assert replay.json() == {"balance_paise": 150}
        conflict = post(restarted, deposit_path, {"amount_paise": 250}, key="deposit-001")
        assert conflict.status_code == 409
        assert conflict.json()["error"] == "idempotency_conflict"
        assert balance(restarted, account_id) == 200


@pytest.mark.parametrize("invalid_amount", [True, 0, -1, 1.0, "100", MAX_BALANCE_PAISE + 1])
def test_deposit_rejects_invalid_amounts(client, invalid_amount):
    account_id = account(client)
    response = post(client, f"/accounts/{account_id}/deposits", {"amount_paise": invalid_amount})
    assert response.status_code == 422
    assert balance(client, account_id) == 0


def test_wallet_routes_require_authentication_and_write_key(client):
    assert client.get("/healthz", headers={"X-API-Key": "wrong"}).status_code == 200
    assert client.get(f"/accounts/{uuid4().hex}/balance", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post("/accounts").status_code == 422
