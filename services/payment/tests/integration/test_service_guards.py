"""Application-service guards independent of the HTTP layer (defence in depth) and audit metadata.

HTTP katmanından bağımsız uygulama servisi korumaları (derinlemesine savunma) ve denetim meta verileri.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError
from finflow_common.events.schemas import Role
from payment_service.services.accounts import AccountServiceClient
from payment_service.services.idempotency import IdempotencyScope
from payment_service.services.payments import PaymentApplicationService, RequestContext
from tests.integration.support import headers, new_key, outbox_events, seed_account


def service(app) -> PaymentApplicationService:
    return app.state.payments


def scope(user: uuid.UUID) -> IdempotencyScope:
    return IdempotencyScope(user, "test.op", new_key(), "f" * 64)


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.ADMIN, Role.AUDITOR])
def test_service_rejects_staff_for_customer_operations(app_factory, role: Role) -> None:
    svc = service(app_factory())
    ctx = RequestContext(Principal(uuid.uuid4(), role))
    with pytest.raises(ApiError) as info:
        svc.create_transfer(ctx, scope(ctx.principal.user_id), source_account_id=uuid.uuid4(),
                            destination_account_id=uuid.uuid4(), amount=Decimal("1"), currency="USD")
    assert info.value.status == 403
    with pytest.raises(ApiError):
        svc.create_withdrawal(ctx, scope(ctx.principal.user_id), account_id=uuid.uuid4(), amount=Decimal("1"),
                              currency="USD")
    with pytest.raises(ApiError):
        svc.refund(ctx, scope(ctx.principal.user_id), uuid.uuid4(), amount=Decimal("1"))


@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.AUDITOR, Role.FRAUD_ANALYST])
def test_service_rejects_non_operators_for_reversal(app_factory, role: Role) -> None:
    ctx = RequestContext(Principal(uuid.uuid4(), role))
    with pytest.raises(ApiError) as info:
        service(app_factory()).reverse(ctx, scope(ctx.principal.user_id), uuid.uuid4(), reason="x")
    assert info.value.status == 403


@pytest.mark.parametrize("role", [Role.AUDITOR, Role.FRAUD_ANALYST])
def test_service_rejects_read_only_staff_for_deposits(app_factory, role: Role) -> None:
    ctx = RequestContext(Principal(uuid.uuid4(), role))
    with pytest.raises(ApiError) as info:
        service(app_factory()).create_deposit(ctx, scope(ctx.principal.user_id), account_id=uuid.uuid4(),
                                              amount=Decimal("1"), currency="USD")
    assert info.value.status == 403


def test_visibility_degrades_to_404_when_account_service_is_down(app_factory) -> None:
    """A customer probing a foreign payment gets 404, never 503, even if lookups fail.

    Hesap sorguları başarısız olsa bile yabancı ödemeyi sorgulayan müşteri 404 alır.
    """
    healthy = TestClient(app_factory())
    acc = seed_account()
    pid = healthy.post("/api/v1/payments/deposits",
                       json={"account_id": str(acc.account_id), "amount": "5.00", "currency": "USD"},
                       headers=headers(uuid.uuid4(), "OPERATOR", key=new_key())).json()["id"]
    from payment_service.db import SessionLocal
    from payment_service.models import AccountDirectoryEntry

    with SessionLocal.begin() as session:  # projection lost the account → lookups go to the Account Service
        session.query(AccountDirectoryEntry).delete()
    down = AccountServiceClient("http://account.test", "t", attempts=1,
                                transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    client = TestClient(app_factory(account_client=down))
    assert client.get(f"/api/v1/payments/{pid}", headers=headers(uuid.uuid4())).status_code == 404
    assert client.get(f"/api/v1/payments/{pid}", headers=headers(uuid.uuid4(), "AUDITOR")).status_code == 200


def test_audit_records_forwarded_client_ip(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    client.post("/api/v1/payments/transfers",
                json={"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
                      "amount": "1.00", "currency": "USD"},
                headers={**headers(src.customer_id, key=new_key()), "X-Forwarded-For": "203.0.113.7, 10.0.0.2"})
    assert outbox_events("audit.recorded")[0].payload["ip"] == "203.0.113.7"
