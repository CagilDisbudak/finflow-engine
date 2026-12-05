"""Chaos ``crash_after_commit`` / ``unavailable`` and database-level guarantees (trigger, constraints).

Chaos senaryoları ve veritabanı düzeyindeki garantiler (tetikleyici, kısıtlar).
"""

from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from finflow_common.chaos import Chaos
from payment_service.db import SessionLocal, engine
from payment_service.models import Payment, PaymentStatusHistory
from tests.integration.support import headers, load_payment, new_key, outbox_events, seed_account


class FakeRedis:
    def __init__(self, values: dict[str, str]) -> None:
        self.values = values

    def get(self, key: str) -> str | None:
        return self.values.get(key)


class SimulatedCrash(BaseException):
    pass


def crashed(exc: BaseException) -> bool:
    """The crash may arrive wrapped in Starlette's task-group ``BaseExceptionGroup``."""
    if isinstance(exc, SimulatedCrash):
        return True
    return isinstance(exc, BaseExceptionGroup) and any(crashed(e) for e in exc.exceptions)


def transfer_body(src, dst) -> dict:
    return {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": "42.00", "currency": "USD"}


def test_crash_after_commit_then_retry_returns_the_stored_response(app_factory, monkeypatch) -> None:
    """The process dies after COMMIT; the client's retry with the same key gets the original payment.

    Süreç COMMIT sonrası ölür; aynı anahtarla yeniden deneme orijinal ödemeyi döndürür.
    """
    exits: list[int] = []

    def fake_exit(code: int) -> None:
        exits.append(code)
        raise SimulatedCrash

    monkeypatch.setattr(os, "_exit", fake_exit)
    chaos = Chaos("payment", client=FakeRedis({"chaos:payment:crash_after_commit": "1"}), ttl_cache=0)
    crashing = TestClient(app_factory(chaos=chaos))
    src, dst = seed_account(), seed_account()
    key = new_key()
    with pytest.raises(BaseException) as info:
        crashing.post("/api/v1/payments/transfers", json=transfer_body(src, dst),
                      headers=headers(src.customer_id, key=key))
    assert crashed(info.value) and exits == [1]
    with SessionLocal() as session:
        [payment] = session.execute(select(Payment)).scalars().all()
    assert len(outbox_events("payment.requested")) == 1  # committed before the crash / çökmeden önce commit

    restarted = TestClient(app_factory())  # "new process" without the fault
    retry = restarted.post("/api/v1/payments/transfers", json=transfer_body(src, dst),
                           headers=headers(src.customer_id, key=key))
    assert retry.status_code == 202 and retry.headers["Idempotent-Replayed"] == "true"
    assert retry.json()["id"] == str(payment.id)
    assert len(outbox_events("payment.requested")) == 1


def test_crash_after_commit_on_cancel(app_factory, monkeypatch) -> None:
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(SimulatedCrash()))
    src, dst = seed_account(), seed_account()
    pid = TestClient(app_factory()).post("/api/v1/payments/transfers", json=transfer_body(src, dst),
                                         headers=headers(src.customer_id, key=new_key())).json()["id"]
    chaos = Chaos("payment", client=FakeRedis({"chaos:payment:crash_after_commit": "1"}), ttl_cache=0)
    with pytest.raises(BaseException) as info:
        TestClient(app_factory(chaos=chaos)).post(f"/api/v1/payments/{pid}/cancel", headers=headers(src.customer_id))
    assert crashed(info.value)
    assert load_payment(pid).cancellation_requested is True


def test_chaos_is_inert_unless_enabled(app_factory, monkeypatch) -> None:
    monkeypatch.delenv("CHAOS_ENABLED", raising=False)
    monkeypatch.setattr(os, "_exit", lambda code: pytest.fail("must not exit"))
    client = TestClient(app_factory(chaos=Chaos("payment", redis_url="redis://127.0.0.1:1/0")))
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=transfer_body(src, dst),
                       headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 202


def test_chaos_unavailable_returns_503_but_keeps_probes_and_internal(app_factory) -> None:
    chaos = Chaos("payment", client=FakeRedis({"chaos:payment:unavailable": "1"}), ttl_cache=0)
    client = TestClient(app_factory(chaos=chaos))
    resp = client.get("/api/v1/payments", headers=headers(uuid.uuid4(), "ADMIN"))
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert client.get("/health/live").status_code == 200


# ------------------------------------------------------------------ database guarantees


def _history_row(client: TestClient) -> tuple[str, int]:
    src, dst = seed_account(), seed_account()
    pid = client.post("/api/v1/payments/transfers", json=transfer_body(src, dst),
                      headers=headers(src.customer_id, key=new_key())).json()["id"]
    with SessionLocal() as session:
        row_id = session.execute(select(PaymentStatusHistory.id)
                                 .where(PaymentStatusHistory.payment_id == uuid.UUID(pid))).scalar_one()
    return pid, row_id


def test_status_history_is_append_only(client: TestClient) -> None:
    pid, row_id = _history_row(client)
    with pytest.raises(DBAPIError, match="append-only"), SessionLocal.begin() as session:
        session.execute(update(PaymentStatusHistory).where(PaymentStatusHistory.id == row_id)
                        .values(to_status="COMPLETED"))
    with pytest.raises(DBAPIError, match="append-only"), SessionLocal.begin() as session:
        session.execute(delete(PaymentStatusHistory).where(PaymentStatusHistory.id == row_id))
    with SessionLocal.begin() as session:  # inserts are allowed
        session.execute(insert(PaymentStatusHistory).values(payment_id=uuid.UUID(pid), from_status="CREATED",
                                                            to_status="VALIDATING", actor="test"))
    with engine.connect() as conn:
        trig = conn.execute(text("SELECT tgname FROM pg_trigger WHERE tgrelid = 'payment_status_history'::regclass "
                                 "AND NOT tgisinternal")).scalars().all()
    assert trig == ["trg_payment_status_history_append_only"]


def test_payment_check_constraints(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    base = {"payment_type": "TRANSFER", "status": "CREATED", "initiator_id": uuid.uuid4(),
            "source_account_id": src.account_id, "destination_account_id": dst.account_id,
            "amount": Decimal("1.00"), "currency": "USD"}
    bad_rows = [
        {**base, "amount": Decimal("0")},
        {**base, "status": "UNKNOWN"},
        {**base, "destination_account_id": src.account_id},
        {**base, "payment_type": "DEPOSIT"},
        {**base, "payment_type": "REFUND"},
        {**base, "currency": "usd"},
    ]
    for row in bad_rows:
        with pytest.raises(IntegrityError), SessionLocal.begin() as session:
            session.execute(insert(Payment).values(id=uuid.uuid4(), **row))
    with SessionLocal() as session:
        assert session.execute(select(func.count()).select_from(Payment)).scalar_one() == 0


def test_idempotency_unique_constraint(client: TestClient) -> None:
    from payment_service.models import IdempotencyKey

    row = {"client_id": uuid.uuid4(), "operation": "transfer.create", "key": "unique-key-1",
           "request_fingerprint": "a" * 64}
    with SessionLocal.begin() as session:
        session.execute(insert(IdempotencyKey).values(**row, expires_at=func.now()))
    with pytest.raises(IntegrityError, match="uq_idempotency_client_operation_key"), SessionLocal.begin() as session:
        session.execute(insert(IdempotencyKey).values(**row, expires_at=func.now()))


def test_orm_metadata_matches_the_migration(database: str) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from payment_service.db import Base

    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert diff == []
