"""Deposits and withdrawals: ownership, roles, the customer deposit limit. / Para yatırma ve çekme."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.integration.support import event_types, headers, new_key, outbox_events, seed_account


def money(account, amount="100.00", currency="USD"):
    return {"account_id": str(account.account_id), "amount": amount, "currency": currency, "description": "cash"}


def test_customer_deposit_into_own_account(client: TestClient) -> None:
    acc = seed_account()
    resp = client.post("/api/v1/payments/deposits", json=money(acc), headers=headers(acc.customer_id, key=new_key()))
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert data["payment_type"] == "DEPOSIT" and data["source_account_id"] is None
    assert data["destination_account_id"] == str(acc.account_id)
    assert event_types(data["id"]) == ["payment.status_changed", "payment.requested", "audit.recorded"]
    assert outbox_events("audit.recorded")[0].payload["action"] == "payment.deposit.create"


def test_customer_deposit_limit(client: TestClient) -> None:
    acc = seed_account()
    ok = client.post("/api/v1/payments/deposits", json=money(acc, "50000.00"),
                     headers=headers(acc.customer_id, key=new_key()))
    assert ok.status_code == 202
    resp = client.post("/api/v1/payments/deposits", json=money(acc, "50000.01"),
                       headers=headers(acc.customer_id, key=new_key()))
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "BUSINESS_RULE_VIOLATION"
    assert resp.json()["error"]["details"] == {"limit": "50000.00"}


def test_customer_cannot_deposit_into_foreign_account(client: TestClient) -> None:
    acc = seed_account()
    resp = client.post("/api/v1/payments/deposits", json=money(acc), headers=headers(uuid.uuid4(), key=new_key()))
    assert resp.status_code == 404


@pytest.mark.parametrize("role", ["OPERATOR", "ADMIN"])
def test_staff_deposit_into_any_account_without_limit(client: TestClient, role: str) -> None:
    acc = seed_account()
    staff = uuid.uuid4()
    resp = client.post("/api/v1/payments/deposits", json=money(acc, "75000.00"),
                       headers=headers(staff, role, key=new_key()))
    assert resp.status_code == 202, resp.text
    assert resp.json()["initiator_id"] == str(staff) and resp.json()["amount"] == "75000.00"
    assert outbox_events("audit.recorded")[0].payload["actor_role"] == role


@pytest.mark.parametrize("role", ["AUDITOR", "FRAUD_ANALYST"])
def test_read_only_staff_cannot_deposit(client: TestClient, role: str) -> None:
    acc = seed_account()
    resp = client.post("/api/v1/payments/deposits", json=money(acc), headers=headers(uuid.uuid4(), role, key=new_key()))
    assert resp.status_code == 403


def test_deposit_checks_account_existence_currency_and_status(client: TestClient) -> None:
    operator = uuid.uuid4()
    ghost = {"account_id": str(uuid.uuid4()), "amount": "1.00", "currency": "USD"}
    resp = client.post("/api/v1/payments/deposits", json=ghost, headers=headers(operator, "OPERATOR", key=new_key()))
    assert resp.status_code == 404
    acc = seed_account(currency="TRY")
    resp = client.post("/api/v1/payments/deposits", json=money(acc, currency="USD"),
                       headers=headers(acc.customer_id, key=new_key()))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "CURRENCY_MISMATCH"
    frozen = seed_account(status="FROZEN")
    resp = client.post("/api/v1/payments/deposits", json=money(frozen),
                       headers=headers(operator, "OPERATOR", key=new_key()))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "ACCOUNT_NOT_ACTIVE"


def test_customer_withdrawal(client: TestClient) -> None:
    acc = seed_account(currency="GBP")
    resp = client.post("/api/v1/payments/withdrawals", json=money(acc, "20.00", "GBP"),
                       headers=headers(acc.customer_id, key=new_key()))
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert data["payment_type"] == "WITHDRAWAL" and data["destination_account_id"] is None
    assert data["source_account_id"] == str(acc.account_id) and data["currency"] == "GBP"
    assert outbox_events("audit.recorded")[0].payload["action"] == "payment.withdrawal.create"


def test_withdrawal_authorization(client: TestClient) -> None:
    acc = seed_account()
    resp = client.post("/api/v1/payments/withdrawals", json=money(acc), headers=headers(uuid.uuid4(), key=new_key()))
    assert resp.status_code == 404
    resp = client.post("/api/v1/payments/withdrawals", json=money(acc),
                       headers=headers(uuid.uuid4(), "OPERATOR", key=new_key()))
    assert resp.status_code == 403
