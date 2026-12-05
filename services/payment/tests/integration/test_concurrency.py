"""Concurrency against a real uvicorn server and PostgreSQL (FR-IDEM-4, INV-13, FR-CON-2).

Gerçek uvicorn sunucusu ve PostgreSQL üzerinde eşzamanlılık testleri.
Threads start together behind a barrier; every request uses its own HTTP connection and DB session.
İş parçacıkları bir bariyerle aynı anda başlar; her istek kendi bağlantısını ve oturumunu kullanır.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from payment_service.db import SessionLocal
from payment_service.models import IdempotencyKey, Payment
from tests.integration.support import (
    FakeOrchestrator,
    headers,
    live_server,
    load_payment,
    new_key,
    outbox_events,
    seed_account,
)

pytestmark = pytest.mark.concurrency


def fire(n: int, request: Callable[[httpx.Client, int], httpx.Response]) -> list[httpx.Response]:
    barrier = threading.Barrier(n)
    results: list[Any] = [None] * n

    def run(i: int) -> None:
        with httpx.Client(timeout=30) as http:
            barrier.wait()
            try:
                results[i] = request(http, i)
            except Exception as exc:  # noqa: BLE001 - surfaced by the assertions below
                results[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert all(isinstance(r, httpx.Response) for r in results), results
    return results


def count(model: Any, *where: Any) -> int:
    with SessionLocal() as session:
        return session.execute(select(func.count()).select_from(model).where(*where)).scalar_one()


def test_simultaneous_identical_requests_create_exactly_one_payment(app_factory) -> None:
    n = 25
    src, dst = seed_account(), seed_account()
    key = new_key()
    body = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": "250.00", "currency": "USD"}
    with live_server(app_factory()) as base:
        responses = fire(n, lambda http, _: http.post(f"{base}/api/v1/payments/transfers", json=body,
                                                      headers=headers(src.customer_id, key=key)))
    assert [r.status_code for r in responses] == [202] * n
    ids = {r.json()["id"] for r in responses}
    assert len(ids) == 1
    assert sum(r.headers.get("Idempotent-Replayed") == "true" for r in responses) == n - 1
    assert count(Payment) == 1 and count(IdempotencyKey) == 1
    assert len(outbox_events("payment.requested")) == 1
    assert len(outbox_events("audit.recorded")) == 1


def test_duplicates_block_on_the_first_transaction_then_replay(app_factory, monkeypatch) -> None:
    """Hold the first request's transaction open: the others must wait on PostgreSQL row locks.

    İlk isteğin işlemi açık tutulur: diğerleri PostgreSQL kilitlerinde beklemek zorundadır.
    """
    from payment_service.services.payments import PaymentApplicationService

    original = PaymentApplicationService._check_active
    calls: list[int] = []

    def slow_check(account: Any, label: str) -> None:
        calls.append(1)
        if len(calls) == 1:
            stop_watch.wait(timeout=5)  # keep the idempotency row locked until waiters are observed
        original(account, label)

    monkeypatch.setattr(PaymentApplicationService, "_check_active", staticmethod(slow_check))
    stop_watch = threading.Event()
    max_waiting = 0

    def watch() -> None:
        nonlocal max_waiting
        from sqlalchemy import text

        with SessionLocal() as session:
            for _ in range(250):
                waiting = session.execute(text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'")).scalar_one()
                max_waiting = max(max_waiting, waiting)
                if max_waiting >= 10:
                    break
                session.rollback()
                threading.Event().wait(0.02)
        stop_watch.set()

    n = 12
    src, dst = seed_account(), seed_account()
    key = new_key()
    body = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": "9.99", "currency": "USD"}
    with live_server(app_factory()) as base:
        watcher = threading.Thread(target=watch)
        watcher.start()
        responses = fire(n, lambda http, _: http.post(f"{base}/api/v1/payments/transfers", json=body,
                                                      headers=headers(src.customer_id, key=key)))
        watcher.join()
    assert max_waiting >= 1, "duplicates did not contend on the idempotency row"
    assert len(calls) == 2  # source + destination checks of the single executing request
    assert {r.status_code for r in responses} == {202} and len({r.json()["id"] for r in responses}) == 1
    assert count(Payment) == 1 and len(outbox_events("payment.requested")) == 1


def test_simultaneous_same_key_different_payloads(app_factory) -> None:
    n = 20
    src, dst = seed_account(), seed_account()
    key = new_key()

    def request(http: httpx.Client, i: int) -> httpx.Response:
        body = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
                "amount": f"{i + 1}.00", "currency": "USD"}
        return http.post(f"{base}/api/v1/payments/transfers", json=body, headers=headers(src.customer_id, key=key))

    with live_server(app_factory()) as base:
        responses = fire(n, request)
    codes = sorted(r.status_code for r in responses)
    assert codes == [202] + [409] * (n - 1)
    assert all(r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED" for r in responses if r.status_code == 409)
    assert count(Payment) == 1 and len(outbox_events("payment.requested")) == 1


def test_simultaneous_distinct_keys_create_distinct_payments(app_factory) -> None:
    n = 20
    src, dst = seed_account(), seed_account()
    body = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": "1.00", "currency": "USD"}
    with live_server(app_factory()) as base:
        responses = fire(n, lambda http, _: http.post(f"{base}/api/v1/payments/transfers", json=body,
                                                      headers=headers(src.customer_id, key=new_key())))
    assert [r.status_code for r in responses] == [202] * n
    assert len({r.json()["id"] for r in responses}) == n == count(Payment)


def test_concurrent_refunds_never_exceed_the_original(app_factory, orchestrator: FakeOrchestrator) -> None:
    """10 × 30.00 refunds of a 100.00 payment: exactly 3 succeed (INV-13). / Tam olarak 3 iade başarılı olur."""
    payer, recipient = seed_account(), seed_account()
    with live_server(app_factory()) as base:
        created = httpx.post(f"{base}/api/v1/payments/transfers",
                             json={"source_account_id": str(payer.account_id),
                                   "destination_account_id": str(recipient.account_id),
                                   "amount": "100.00", "currency": "USD"},
                             headers=headers(payer.customer_id, key=new_key()))
        original_id = created.json()["id"]
        orchestrator.complete(original_id)
        responses = fire(10, lambda http, _: http.post(f"{base}/api/v1/payments/{original_id}/refund",
                                                       json={"amount": "30.00"},
                                                       headers=headers(recipient.customer_id, key=new_key())))
    codes = sorted(r.status_code for r in responses)
    assert codes == [202] * 3 + [422] * 7
    assert all(r.json()["error"]["code"] == "REFUND_EXCEEDS_ORIGINAL" for r in responses if r.status_code == 422)
    assert load_payment(original_id).refunded_amount == Decimal("90.0000")
    with SessionLocal() as session:
        refunded = session.execute(select(func.sum(Payment.amount)).where(
            Payment.original_payment_id == uuid.UUID(original_id))).scalar_one()
    assert refunded == Decimal("90.0000")
