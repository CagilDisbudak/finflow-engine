"""Kafka event explorer API. / Kafka olay gezgini API'si."""

from __future__ import annotations

import uuid

import pytest

from finflow_common.events.schemas import Role
from finflow_common.messaging.producer import InMemoryProducer

from events.consumers import build_processor
from tests.factories import account_created, at, payment_requested, payment_status

pytestmark = pytest.mark.django_db


@pytest.fixture
def logged():
    processor = build_processor(InMemoryProducer())
    pid, alice, acc = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    req = payment_requested(pid, initiator=alice, src=acc, dst=uuid.uuid4(), requested_at=at(0),
                            description="Birthday gift")
    status = payment_status(pid, None, "CREATED", initiator=alice, src=acc, dst=None, changed_at=at(1))
    acct = account_created(acc, alice, created_at=at(-60))
    for i, env in enumerate((req, status, acct)):
        processor.process(env.event_type, env.key, env.to_bytes(), env.kafka_headers(), 2, 100 + i)
    processor.process("dlq.fraud-service", req.key, req.to_bytes(),
                      [("x-original-topic", b"payment.requested"), ("x-error", b"boom")], 0, 5)
    return {"req": req, "status": status, "acct": acct, "pid": pid}


def test_list_and_filters(client_for, logged):
    c = client_for(Role.OPERATOR)
    body = c.get("/api/v1/events").json()
    assert body["total"] == 4
    first = body["items"][0]
    assert {"event_id", "topic", "partition", "offset", "payload", "is_dlq", "correlation_id"} <= set(first)

    def total(q: str) -> int:
        resp = c.get(f"/api/v1/events?{q}")
        assert resp.status_code == 200, resp.content
        return resp.json()["total"]

    assert total("topic=payment.requested") == 1
    assert total("event_type=payment.requested") == 2  # original + DLQ copy
    assert total("is_dlq=true") == 1
    assert total(f"correlation_id={logged['req'].correlation_id}") == 2
    assert total(f"key={logged['pid']}") == 3
    assert total("producer=account-service") == 1
    assert total("search=Birthday") == 2
    assert total(f"search={logged['status'].event_id}") == 1
    assert total("search=boom") == 1
    assert total("date_from=2026-12-05T12:00:00Z") == 3
    assert total("date_to=2026-12-05T11:59:59Z") == 1


def test_detail_with_envelope_and_occurrences(client_for, logged):
    req = logged["req"]
    resp = client_for(Role.AUDITOR).get(f"/api/v1/events/{req.event_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["envelope"]["event_id"] == str(req.event_id)
    assert body["envelope"]["payload"]["description"] == "Birthday gift"
    assert body["kafka"] == {"topic": "payment.requested", "partition": 2, "offset": 100}
    assert body["is_dlq"] is False
    assert [(o["topic"], o["is_dlq"]) for o in body["occurrences"]] == [("payment.requested", False),
                                                                       ("dlq.fraud-service", True)]
    assert body["headers"]["event_type"] == "payment.requested"
    assert client_for(Role.ADMIN).get(f"/api/v1/events/{uuid.uuid4()}").status_code == 404


def test_topics_counts(client_for, logged):
    items = {i["topic"]: i for i in client_for(Role.ADMIN).get("/api/v1/events/topics").json()["items"]}
    assert items["payment.requested"]["count"] == 1 and items["payment.requested"]["last_event_at"]
    assert items["dlq.fraud-service"]["count"] == 1 and items["dlq.fraud-service"]["is_dlq"] is True
    assert items["ledger.posted"]["count"] == 0 and items["ledger.posted"]["last_event_at"] is None
    assert "account.commands" in items
