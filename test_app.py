import os
from fastapi.testclient import TestClient

os.environ["LEDGER_DB"] = "test_tenant_ledger.db"

from app import app, init_db


client = TestClient(app)
HEADERS = {"X-Firm-ID": "northbridge"}


def setup_function():
    if os.path.exists("test_tenant_ledger.db"):
        os.unlink("test_tenant_ledger.db")
    init_db()


def teardown_module():
    if os.path.exists("test_tenant_ledger.db"):
        os.unlink("test_tenant_ledger.db")


def test_tenant_isolation_and_balance():
    one = client.post(
        "/v1/transactions",
        headers=HEADERS,
        json={
            "client_reference": "opaque-1",
            "external_id": "dep-1",
            "transaction_type": "deposit",
            "amount_cents": 5000,
            "currency": "USD",
            "occurred_on": "2026-11-01",
        },
    )
    assert one.status_code == 201
    assert client.get(
        "/v1/clients/opaque-1/balance", headers={"X-Firm-ID": "harbor"}
    ).json()["balance_cents"] == 0
    assert client.get(
        "/v1/clients/opaque-1/balance", headers=HEADERS
    ).json()["balance_cents"] == 5000


def test_bulk_partial_success_rejects_bad_and_duplicate_rows():
    response = client.post(
        "/v1/transactions/bulk",
        headers=HEADERS,
        json={
            "transactions": [
                {
                    "client_reference": "client-a",
                    "external_id": "good-1",
                    "transaction_type": "withdrawal",
                    "amount_cents": 125,
                    "currency": "USD",
                    "occurred_on": "2026-11-01",
                },
                {
                    "client_reference": "client-a",
                    "external_id": "bad-1",
                    "transaction_type": "fee",
                    "amount_cents": 100,
                    "currency": "XYZ",
                    "occurred_on": "2026-11-01",
                },
            ]
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 1
    assert body["rejected"] == 1

    second = client.post(
        "/v1/transactions/bulk",
        headers=HEADERS,
        json={
            "transactions": [
                {
                    "client_reference": "client-a",
                    "external_id": "good-1",
                    "transaction_type": "withdrawal",
                    "amount_cents": 125,
                    "currency": "USD",
                    "occurred_on": "2026-11-01",
                }
            ]
        },
    )
    assert second.json()["rejected"] == 1
    assert "Duplicate" in second.json()["results"][0]["reason"]


def test_as_of_balance_and_monthly_summary():
    for external_id, kind, amount, occurred in [
        ("m-dep", "deposit", 10000, "2026-10-10"),
        ("m-fee", "fee", 500, "2026-11-05"),
    ]:
        response = client.post(
            "/v1/transactions",
            headers=HEADERS,
            json={
                "client_reference": "client-b",
                "external_id": external_id,
                "transaction_type": kind,
                "amount_cents": amount,
                "currency": "USD",
                "occurred_on": occurred,
            },
        )
        assert response.status_code == 201

    balance = client.get(
        "/v1/clients/client-b/balance",
        params={"as_of": "2026-10-31"},
        headers=HEADERS,
    )
    assert balance.json()["balance_cents"] == 10000

    summary = client.get(
        "/v1/clients/client-b/summary",
        params={"year": 2026, "month": 11},
        headers=HEADERS,
    )
    assert summary.json()["summary"]["fee"] == 500
    assert summary.json()["net_change_cents"] == -500


def test_correction_preserves_history():
    created = client.post(
        "/v1/transactions",
        headers=HEADERS,
        json={
            "client_reference": "client-c",
            "external_id": "mistake",
            "transaction_type": "deposit",
            "amount_cents": 3000,
            "currency": "USD",
            "occurred_on": "2026-11-10",
        },
    )
    transaction_id = created.json()["id"]
    corrected = client.post(
        f"/v1/transactions/{transaction_id}/correction",
        headers=HEADERS,
        json={"external_id": "correction-1", "reason": "Wrong amount"},
    )
    assert corrected.status_code == 200

    history = client.get(
        "/v1/clients/client-c/history", headers=HEADERS
    ).json()["transactions"]
    assert any(row["status"] == "reversed" for row in history)

    balance = client.get(
        "/v1/clients/client-c/balance", headers=HEADERS
    ).json()
    assert balance["balance_cents"] == 0

    events = client.get("/v1/audit", headers=HEADERS).json()["events"]
    assert any(
        event["action"] == "correction" and event["details"] == "Wrong amount"
        for event in events
    )
