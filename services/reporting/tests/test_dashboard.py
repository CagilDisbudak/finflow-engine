"""Dashboard metric calculations, customer scoping, time series and Kafka lag.

Gösterge metrik hesapları, müşteri kapsamı, zaman serisi ve Kafka gecikmesi.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from finflow_common.events.schemas import Role

from projections.models import SagaFact
from reports import services
from tests.factories import account_created, deliver, fraud_checked, payment_lifecycle

pytestmark = pytest.mark.django_db


@pytest.fixture
def bank():
    """Two customers with accounts and a mix of payments. / İki müşteri ve karışık ödemeler."""
    now = timezone.now()
    alice, bob, carol = (uuid.uuid4() for _ in range(3))
    a1, b1, c1, c2 = (uuid.uuid4() for _ in range(4))
    for acc, owner, cur in ((a1, alice, "USD"), (b1, bob, "USD"), (c1, carol, "EUR"), (c2, carol, "EUR")):
        deliver(account_created(acc, owner, currency=cur, created_at=now - timedelta(days=40)))
    p = {name: uuid.uuid4() for name in ("p1", "p2", "p3", "p4", "p5", "old")}
    start = now - timedelta(minutes=10)
    plans = [
        (p["p1"], alice, a1, b1, "100.00", "USD", 0.2, "COMPLETED"),
        (p["p2"], alice, a1, b1, "50.00", "USD", 0.6, "COMPLETED"),
        (p["p3"], carol, c1, c2, "200.00", "EUR", 0.4, "COMPLETED"),
        (p["p4"], carol, c1, c2, "75.00", "EUR", 0.1, "FAILED"),
        (p["p5"], carol, c1, c2, "10.00", "EUR", 0.1, "PROCESSING"),
    ]
    for pid, who, src, dst, amount, cur, step, final in plans:
        for env in payment_lifecycle(pid, initiator=who, src=src, dst=dst, amount=amount, currency=cur,
                                     start=start, step_seconds=step, final=final):
            deliver(env)
    for env in payment_lifecycle(p["old"], initiator=alice, src=a1, dst=b1, amount="999.00",
                                 start=now - timedelta(days=2)):
        deliver(env)
    deliver(fraud_checked(p["p1"], risk_level="LOW", decision="APPROVE", occurred_at=start))
    deliver(fraud_checked(p["p3"], risk_level="HIGH", decision="REVIEW", alert_id=uuid.uuid4(), occurred_at=start))
    deliver(fraud_checked(p["p4"], risk_level="CRITICAL", decision="REJECT", alert_id=uuid.uuid4(),
                          occurred_at=start))
    SagaFact.objects.create(saga_id=uuid.uuid4(), payment_id=p["p5"], status="RUNNING")
    SagaFact.objects.create(saga_id=uuid.uuid4(), payment_id=p["p1"], status="COMPLETED")
    return {"alice": alice, "bob": bob, "carol": carol, "a1": a1, **p}


def test_staff_metrics(client_for, bank, monkeypatch):
    monkeypatch.setattr(services, "fetch_consumer_lag", lambda: [
        {"group": "payment-service", "topic": "payment.commands", "lag": 3, "partitions": 6},
        {"group": "reporting-service", "topic": "ledger.posted", "lag": 4, "partitions": 6}])
    body = client_for(Role.OPERATOR).get("/api/v1/dashboard/metrics?window=24h").json()
    assert body["window"] == "24h" and body["scope"] == "global"
    assert body["total_transactions"] == 5
    assert (body["successful_transactions"], body["failed_transactions"], body["pending_transactions"]) == (3, 1, 1)
    assert body["success_rate"] == 0.75
    assert body["avg_processing_latency_ms"] == 2000.0  # (1000 + 3000 + 2000) / 3
    assert body["transactions_per_second"] == round(5 / 86400, 4)
    assert body["total_volume"] == [{"currency": "EUR", "amount": "200.00"}, {"currency": "USD", "amount": "150.00"}]
    assert body["risk_distribution"] == {"LOW": 1, "MEDIUM": 0, "HIGH": 1, "CRITICAL": 1}
    assert body["flagged_transactions"] == 2
    assert body["kafka_consumer_lag"] == 7
    assert body["active_sagas"] == 1 and body["active_sagas_source"] == "projection"  # orchestrator down
    assert body["generated_at"].endswith("Z")


def test_window_includes_older_payments(client_for, bank):
    body = client_for(Role.ADMIN).get("/api/v1/dashboard/metrics?window=7d").json()
    assert body["total_transactions"] == 6 and body["successful_transactions"] == 4
    assert {"currency": "USD", "amount": "1149.00"} in body["total_volume"]
    assert body["kafka_consumer_lag"] is None  # Kafka unreachable → null
    one_hour = client_for(Role.ADMIN).get("/api/v1/dashboard/metrics?window=1h").json()
    assert one_hour["transactions_per_second"] == round(5 / 3600, 4)


def test_customer_scope(client_for, bank):
    alice = client_for(Role.CUSTOMER, user_id=bank["alice"]).get("/api/v1/dashboard/metrics").json()
    assert alice["scope"] == "customer"
    assert (alice["total_transactions"], alice["successful_transactions"], alice["failed_transactions"]) == (2, 2, 0)
    assert alice["success_rate"] == 1.0
    assert alice["total_volume"] == [{"currency": "USD", "amount": "150.00"}]
    assert alice["risk_distribution"] == {"LOW": 1, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    assert alice["flagged_transactions"] == 0
    assert alice["kafka_consumer_lag"] is None and alice["active_sagas"] is None
    # bob only receives money: payments touching his account are in scope
    bob = client_for(Role.CUSTOMER, user_id=bank["bob"]).get("/api/v1/dashboard/metrics").json()
    assert bob["total_transactions"] == 2
    stranger = client_for(Role.CUSTOMER).get("/api/v1/dashboard/metrics").json()
    assert stranger["total_transactions"] == 0 and stranger["success_rate"] == 0.0
    assert stranger["avg_processing_latency_ms"] == 0.0 and stranger["total_volume"] == []


def test_invalid_window(client_for):
    resp = client_for(Role.ADMIN).get("/api/v1/dashboard/metrics?window=2h")
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_active_sagas_from_orchestrator_and_cached(client_for, monkeypatch):
    calls = []

    class Orchestrator:
        def get(self, path, params=None):
            calls.append(path)
            return {"active": 9, "by_status": {"RUNNING": 9}}

    monkeypatch.setattr(services, "orchestrator_stats_client", lambda: Orchestrator())
    c = client_for(Role.AUDITOR)
    for _ in range(3):
        body = c.get("/api/v1/dashboard/metrics").json()
        assert body["active_sagas"] == 9 and body["active_sagas_source"] == "orchestrator"
    assert calls == ["/internal/v1/sagas/stats"]


def test_kafka_lag_endpoint_and_short_cache(client_for, monkeypatch):
    calls = []

    def lag():
        calls.append(1)
        return [{"group": "ledger-service", "topic": "ledger.commands", "lag": 5, "partitions": 6}]

    monkeypatch.setattr(services, "fetch_consumer_lag", lag)
    for role in (Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN):
        resp = client_for(role).get("/api/v1/dashboard/kafka-lag")
        assert resp.status_code == 200
        assert resp.json() == {"items": [{"group": "ledger-service", "topic": "ledger.commands", "lag": 5,
                                          "partitions": 6}], "total_lag": 5}
    assert len(calls) == 1  # cached for KAFKA_LAG_CACHE_SECONDS
    assert client_for(Role.CUSTOMER).get("/api/v1/dashboard/kafka-lag").status_code == 403


def test_kafka_lag_unavailable_is_503(client_for):
    resp = client_for(Role.ADMIN).get("/api/v1/dashboard/kafka-lag")
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_fetch_consumer_lag_uses_broker_probe(monkeypatch, settings):
    settings.KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"  # nothing listens there
    settings.KAFKA_LAG_TIMEOUT_SECONDS = 0.5
    monkeypatch.undo()
    with pytest.raises(Exception):  # noqa: B017 - confluent KafkaException
        services.fetch_consumer_lag()


def test_timeseries_buckets(client_for, bank):
    body = client_for(Role.ADMIN).get("/api/v1/dashboard/timeseries?window=1h&bucket=15m").json()
    assert body["bucket"] == "15m" and body["scope"] == "global"
    items = body["items"]
    assert 4 <= len(items) <= 5
    assert sum(i["volume"] for i in items) == 5
    assert sum(i["completed"] for i in items) == 3
    assert sum(i["failed"] for i in items) == 1 and sum(i["pending"] for i in items) == 1
    assert all(i["bucket_start"].endswith("Z") for i in items)
    default = client_for(Role.ADMIN).get("/api/v1/dashboard/timeseries?window=24h").json()
    assert default["bucket"] == "1h" and 24 <= len(default["items"]) <= 25
    customer = client_for(Role.CUSTOMER, user_id=bank["alice"]).get("/api/v1/dashboard/timeseries?window=1h").json()
    assert customer["scope"] == "customer" and sum(i["volume"] for i in customer["items"]) == 2


def test_timeseries_validation(client_for):
    c = client_for(Role.ADMIN)
    assert c.get("/api/v1/dashboard/timeseries?bucket=7m").status_code == 400
    assert c.get("/api/v1/dashboard/timeseries?window=30d&bucket=1m").status_code == 400  # too many buckets
