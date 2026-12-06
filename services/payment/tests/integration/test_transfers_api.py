"""Transfer API: happy paths, validation, authorization and Account Service fallback (real PostgreSQL).

Transfer API'si: başarılı akışlar, doğrulama, yetkilendirme ve Hesap Servisi yedeği.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from finflow_common.events.schemas import PaymentRequested
from payment_service.db import SessionLocal
from payment_service.models import IdempotencyKey, Payment
from payment_service.services.accounts import AccountServiceClient
from tests.integration.support import (
    directory_entry,
    event_types,
    headers,
    history,
    load_payment,
    new_key,
    outbox_events,
    seed_account,
)


def body(src, dst=None, amount="200.00", currency="USD", **extra):
    data = {"source_account_id": str(src.account_id), "amount": amount, "currency": currency, **extra}
    if dst is not None:
        data["destination_account_id"] = str(dst.account_id)
    return data


def count(model) -> int:
    with SessionLocal() as session:
        return session.execute(select(func.count()).select_from(model)).scalar_one()


def test_create_transfer_writes_payment_history_and_outbox(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst, description="Rent"),
                       headers={**headers(src.customer_id, key=new_key()), "X-Correlation-ID": "corr-transfer-1"})
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert "Idempotent-Replayed" not in resp.headers
    assert data["status"] == "CREATED" and data["payment_type"] == "TRANSFER"
    assert data["amount"] == "200.00" and data["refunded_amount"] == "0.00" and data["currency"] == "USD"
    assert data["initiator_id"] == str(src.customer_id)
    assert data["source_account_id"] == str(src.account_id)
    assert data["destination_account_id"] == str(dst.account_id)
    assert data["description"] == "Rent" and data["scheduled_for"] is None and "status_history" not in data

    payment = load_payment(data["id"])
    assert payment.amount == Decimal("200.0000") and isinstance(payment.amount, Decimal)
    assert payment.dispatched_at is not None and payment.correlation_id == "corr-transfer-1"
    [row] = history(data["id"])
    assert (row.from_status, row.to_status, row.actor) == (None, "CREATED", f"customer:{src.customer_id}")

    assert event_types(data["id"]) == ["payment.status_changed", "payment.requested", "audit.recorded"]
    [requested] = outbox_events("payment.requested")
    assert requested.correlation_id == "corr-transfer-1" and requested.producer == "payment-service"
    assert requested.key == data["id"] and requested.payload["amount"] == "200.00"
    PaymentRequested.model_validate(requested.payload)
    [audit] = outbox_events("audit.recorded")
    assert audit.payload["action"] == "payment.transfer.create" and audit.payload["actor_role"] == "CUSTOMER"
    assert audit.payload["resource_id"] == data["id"]
    [changed] = outbox_events("payment.status_changed")
    assert changed.payload["from_status"] is None and changed.payload["to_status"] == "CREATED"


def test_transfer_by_account_number_and_wallet_types(client: TestClient) -> None:
    src = seed_account(account_type="WALLET")
    dst = seed_account(account_type="WALLET")
    spaced = " ".join(dst.account_number[i:i + 4] for i in range(0, len(dst.account_number), 4)).lower()
    resp = client.post("/api/v1/payments/transfers",
                       json=body(src, destination_account_number=spaced),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 202, resp.text
    assert resp.json()["payment_type"] == "WALLET_TRANSFER"
    assert resp.json()["destination_account_id"] == str(dst.account_id)

    checking = seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(src, checking),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.json()["payment_type"] == "TRANSFER"


@pytest.mark.parametrize("amount", [200.5, 200, "1.001", "0", "-5.00"])
def test_invalid_amounts_rejected_before_anything_is_stored(client: TestClient, amount: object) -> None:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst, amount=amount),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 400
    error = resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(e["field"] == "amount" for e in error["details"]["errors"])
    assert count(Payment) == 0 and count(IdempotencyKey) == 0


def test_currency_mismatches(client: TestClient) -> None:
    src, dst_eur = seed_account(), seed_account(currency="EUR")
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst_eur, currency="EUR"),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "CURRENCY_MISMATCH"
    # Cross-currency without a quote → FX_QUOTE_REQUIRED (see test_fx_api.py). / Teklifsiz dövizli transfer.
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst_eur),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "FX_QUOTE_REQUIRED"
    assert resp.json()["error"]["details"] == {"source_currency": "USD", "destination_currency": "EUR"}
    assert count(Payment) == 0


def test_same_account_rejected_by_id_and_by_number(client: TestClient) -> None:
    src = seed_account()
    for extra in ({"destination_account_id": str(src.account_id)},
                  {"destination_account_number": src.account_number}):
        resp = client.post("/api/v1/payments/transfers", json=body(src, **extra),
                           headers=headers(src.customer_id, key=new_key()))
        assert resp.status_code == 400 and resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_both_or_no_destination_is_a_validation_error(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst, destination_account_number=dst.account_number),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 400
    resp = client.post("/api/v1/payments/transfers", json=body(src), headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 400


def test_source_must_be_owned_and_known(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    intruder = uuid.uuid4()
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst), headers=headers(intruder, key=new_key()))
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "NOT_FOUND"
    ghost = {"source_account_id": str(uuid.uuid4()), "destination_account_id": str(dst.account_id),
             "amount": "1.00", "currency": "USD"}
    resp = client.post("/api/v1/payments/transfers", json=ghost, headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 404


def test_unknown_destination(client: TestClient) -> None:
    src = seed_account()
    resp = client.post("/api/v1/payments/transfers",
                       json=body(src, destination_account_id=str(uuid.uuid4())),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 404
    resp = client.post("/api/v1/payments/transfers", json=body(src, destination_account_number="FF0000000000000000"),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 404


def test_inactive_accounts(client: TestClient) -> None:
    frozen = seed_account(status="FROZEN")
    dst = seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(frozen, dst),
                       headers=headers(frozen.customer_id, key=new_key()))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
    src, closed = seed_account(), seed_account(status="CLOSED")
    resp = client.post("/api/v1/payments/transfers", json=body(src, closed),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 422 and resp.json()["error"]["details"]["status"] == "CLOSED"


@pytest.mark.parametrize("role", ["OPERATOR", "ADMIN", "AUDITOR", "FRAUD_ANALYST"])
def test_staff_cannot_create_transfers(client: TestClient, role: str) -> None:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst),
                       headers=headers(uuid.uuid4(), role, key=new_key()))
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "PERMISSION_DENIED"


def test_authentication_required(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst), headers={"Idempotency-Key": new_key()})
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    resp = client.post("/api/v1/payments/transfers", json=body(src, dst),
                       headers={"Authorization": "Bearer not-a-jwt", "Idempotency-Key": new_key()})
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "TOKEN_INVALID"


# ------------------------------------------------------------------ Account Service fallback


def _account_payload(account_id: uuid.UUID, customer_id: uuid.UUID, number: str, **extra: str) -> dict:
    return {"account_id": str(account_id), "customer_id": str(customer_id), "account_number": number,
            "currency": "USD", "account_type": "CHECKING", "status": "ACTIVE", **extra}


def test_fallback_to_account_service_and_cache_in_projection(app_factory) -> None:
    src = seed_account()
    remote_id, remote_owner = uuid.uuid4(), uuid.uuid4()
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert request.headers["X-Internal-Token"] == "test-internal-token-payment"
        known = (f"/internal/v1/accounts/{remote_id}", "/internal/v1/accounts/by-number/FF9999000011112222")
        if request.url.path in known:
            return httpx.Response(200, json=_account_payload(remote_id, remote_owner, "FF99 9900 0011 1122 22"))
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})

    account_client = AccountServiceClient("http://account.test", "test-internal-token-payment",
                                          transport=httpx.MockTransport(handler), attempts=1)
    client = TestClient(app_factory(account_client=account_client))
    resp = client.post("/api/v1/payments/transfers", json=body(src, destination_account_number="FF9999000011112222"),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 202, resp.text
    assert resp.json()["destination_account_id"] == str(remote_id)
    entry = directory_entry(remote_id)
    assert entry is not None and entry.source == "API" and entry.account_number == "FF9999000011112222"

    # Second lookup is served by the projection (no extra HTTP call). / İkinci sorgu projeksiyondan gelir.
    before = len(calls)
    resp = client.post("/api/v1/payments/transfers", json=body(src, destination_account_id=str(remote_id)),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 202 and len(calls) == before

    resp = client.post("/api/v1/payments/transfers", json=body(src, destination_account_id=str(uuid.uuid4())),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 404


def test_account_service_outage_returns_503_and_opens_circuit(app_factory) -> None:
    src = seed_account()
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(500)

    account_client = AccountServiceClient("http://account.test", "t", transport=httpx.MockTransport(handler),
                                          attempts=2, retry_base=0.001)
    client = TestClient(app_factory(account_client=account_client))
    codes = []
    for _ in range(6):
        resp = client.post("/api/v1/payments/transfers", json=body(src, destination_account_id=str(uuid.uuid4())),
                           headers=headers(src.customer_id, key=new_key()))
        codes.append(resp.json()["error"]["code"])
    assert codes[0] == "SERVICE_UNAVAILABLE" and len(attempts) >= 2  # retried before giving up
    assert codes[-1] == "CIRCUIT_OPEN"
    assert count(Payment) == 0


def test_account_service_unexpected_4xx_is_reported_as_unavailable() -> None:
    client = AccountServiceClient("http://account.test", "t",
                                  transport=httpx.MockTransport(lambda r: httpx.Response(403)), attempts=1)
    with pytest.raises(Exception) as info:
        client.account_by_id(uuid.uuid4())
    assert getattr(info.value, "code", None) == "SERVICE_UNAVAILABLE"
    transport_error = AccountServiceClient(
        "http://account.test", "t", attempts=1,
        transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))))
    with pytest.raises(Exception) as info:
        transport_error.account_by_number("FF0000000000")
    assert getattr(info.value, "code", None) == "SERVICE_UNAVAILABLE"
