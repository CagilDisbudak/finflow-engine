"""Scheduled transfers (FR-PAY-3): no event until due, dispatched once by Celery beat. / Zamanlanmış transferler."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, update

from payment_service.celery_app import celery_app
from payment_service.db import SessionLocal, messaging
from payment_service.models import Payment
from payment_service.services.scheduler import ScheduledPaymentDispatcher
from payment_service.tasks import dispatch_scheduled_payments
from tests.integration.support import event_types, headers, load_payment, new_key, outbox_events, seed_account


def schedule(client: TestClient, src, dst, *, when: datetime, amount: str = "10.00",
             correlation: str | None = None):
    extra = {"X-Correlation-ID": correlation} if correlation else {}
    return client.post("/api/v1/payments/transfers",
                       json={"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
                             "amount": amount, "currency": "USD", "scheduled_for": when.isoformat()},
                       headers={**headers(src.customer_id, key=new_key()), **extra})


def make_all_due() -> None:
    with SessionLocal.begin() as session:
        session.execute(update(Payment).where(Payment.scheduled_for.is_not(None))
                        .values(scheduled_for=func.now() - timedelta(seconds=1)))


def dispatcher(batch_size: int = 100) -> ScheduledPaymentDispatcher:
    return ScheduledPaymentDispatcher(SessionLocal, messaging, batch_size=batch_size)


def test_scheduled_payment_waits_then_is_dispatched_once(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    when = datetime.now(UTC) + timedelta(hours=3)
    resp = schedule(client, src, dst, when=when, correlation="corr-scheduled-1")
    assert resp.status_code == 202
    data = resp.json()
    assert data["status"] == "CREATED"
    assert datetime.fromisoformat(data["scheduled_for"]) == when
    assert event_types(data["id"]) == ["payment.status_changed", "audit.recorded"]  # no payment.requested yet
    assert load_payment(data["id"]).dispatched_at is None

    assert dispatcher().dispatch_due() == 0
    make_all_due()
    assert dispatcher().dispatch_due() == 1
    assert dispatcher().dispatch_due() == 0
    [requested] = outbox_events("payment.requested")
    assert requested.key == data["id"] and requested.correlation_id == "corr-scheduled-1"
    payment = load_payment(data["id"])
    assert payment.dispatched_at is not None and payment.status == "CREATED"


def test_cancelled_scheduled_payment_is_never_dispatched(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    pid = schedule(client, src, dst, when=datetime.now(UTC) + timedelta(days=1)).json()["id"]
    assert client.post(f"/api/v1/payments/{pid}/cancel", headers=headers(src.customer_id)).status_code == 200
    make_all_due()
    assert dispatcher().dispatch_due() == 0 and outbox_events("payment.requested") == []


def test_past_schedule_is_immediate_and_far_future_rejected(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    resp = schedule(client, src, dst, when=datetime.now(UTC) - timedelta(minutes=1))
    assert resp.status_code == 202 and resp.json()["scheduled_for"] is None
    assert len(outbox_events("payment.requested")) == 1
    resp = schedule(client, src, dst, when=datetime.now(UTC) + timedelta(days=400))
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_batches_and_celery_task(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    for i in range(5):
        schedule(client, src, dst, when=datetime.now(UTC) + timedelta(hours=1), amount=f"{i + 1}.00")
    make_all_due()
    assert dispatcher(batch_size=2).dispatch_due() == 5
    for i in range(3):
        schedule(client, src, dst, when=datetime.now(UTC) + timedelta(hours=1), amount=f"{i + 1}.50")
    make_all_due()
    assert dispatch_scheduled_payments.apply().get() == 3
    assert len(outbox_events("payment.requested")) == 8


def test_concurrent_dispatchers_never_double_dispatch(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    for i in range(30):
        schedule(client, src, dst, when=datetime.now(UTC) + timedelta(hours=1), amount=f"{i + 1}.00")
    make_all_due()
    results: list[int] = []
    barrier = threading.Barrier(4)

    def run() -> None:
        barrier.wait()
        results.append(dispatcher(batch_size=5).dispatch_due())

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 30
    requested = outbox_events("payment.requested")
    assert len(requested) == 30 and len({e.key for e in requested}) == 30


def test_beat_schedule_configuration() -> None:
    schedule_conf = celery_app.conf.beat_schedule
    assert schedule_conf["dispatch-scheduled-payments"]["schedule"] == 15.0
    assert schedule_conf["dispatch-scheduled-payments"]["task"] == "payment_service.tasks.dispatch_scheduled_payments"
    assert schedule_conf["purge-expired-idempotency-keys"]["schedule"] == 3600.0
    assert celery_app.conf.timezone == "UTC"
