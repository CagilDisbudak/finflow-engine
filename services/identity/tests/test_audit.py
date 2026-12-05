"""Audit store: idempotent consumer, append-only trigger, query API, end-to-end via the outbox.

Denetim deposu: idempotent tüketici, yalnızca eklemeli tetikleyici, sorgu API'si, outbox üzerinden uçtan uca.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.db import DatabaseError, connection, transaction
from finflow_common.chaos import Chaos
from finflow_common.events.envelope import EventEnvelope, new_event
from finflow_common.messaging.consumer import MessageContext, Outcome
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.django_app.models import ProcessedEvent

from audit.consumers import AUDIT_CONSUMER, handle_audit_recorded
from audit.models import AuditLog, AuditLogImmutableError
from tests.helpers import STRONG_PASSWORD, FakeRedis, make_processor, relay_outbox_to_audit_store

LOGS = "/api/v1/audit/logs"


def audit_envelope(**overrides):
    payload = {
        "audit_id": str(uuid.uuid4()),
        "service": "payment-service",
        "actor_id": str(uuid.uuid4()),
        "actor_role": "CUSTOMER",
        "action": "payment.transfer.create",
        "resource_type": "payment",
        "resource_id": str(uuid.uuid4()),
        "outcome": "SUCCESS",
        "ip": "10.0.0.1",
        "details": {"amount": "200.00"},
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    payload.update(overrides.pop("payload", {}))
    return new_event("audit.recorded", payload, producer=payload["service"], key=payload["resource_id"] or "k",
                     correlation_id=overrides.pop("correlation_id", "corr-" + uuid.uuid4().hex[:12]))


# ------------------------------------------------------------------------------------------------
# Consumer / Tüketici
# ------------------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_same_event_twice_stores_one_row():
    processor = make_processor()
    env = audit_envelope()
    assert processor.process("audit.recorded", env.key, env.to_bytes()) is Outcome.PROCESSED
    assert processor.process("audit.recorded", env.key, env.to_bytes()) is Outcome.PROCESSED  # duplicate
    assert AuditLog.objects.count() == 1
    assert ProcessedEvent.objects.filter(consumer=AUDIT_CONSUMER, event_id=env.event_id).count() == 1

    row = AuditLog.objects.get()
    assert str(row.id) == env.payload["audit_id"]
    assert row.event_id == env.event_id
    assert row.service == "payment-service"
    assert row.action == "payment.transfer.create"
    assert row.ip == "10.0.0.1"
    assert row.correlation_id == env.correlation_id
    assert row.producer == "payment-service"
    assert row.details == {"amount": "200.00"}


@pytest.mark.django_db
def test_same_audit_id_with_new_event_id_is_not_duplicated():
    """Natural key (audit_id) protects even when a producer re-publishes with a new event_id."""
    first = audit_envelope()
    again = new_event("audit.recorded", first.payload, producer="payment-service", key=first.key,
                      correlation_id=first.correlation_id)
    ctx = MessageContext("audit.recorded", "audit.recorded")
    handle_audit_recorded(first, ctx)
    handle_audit_recorded(again, ctx)
    assert AuditLog.objects.count() == 1


@pytest.mark.django_db
def test_ingest_masks_sensitive_details_and_sanitises_fields():
    env = audit_envelope(payload={"details": {"password": "hunter2", "token": "abc", "email": "jane@example.test",
                                              "nested": {"refresh": "x"}},
                                  "ip": "not-an-ip", "action": "a" * 400})
    handle_audit_recorded(env, MessageContext("audit.recorded", "audit.recorded"))
    row = AuditLog.objects.get()
    assert row.details["password"] == "***"
    assert row.details["token"] == "***"
    assert row.details["nested"]["refresh"] == "***"
    assert row.details["email"] != "jane@example.test"
    assert row.ip is None
    assert len(row.action) == 150


@pytest.mark.django_db
def test_schema_invalid_payload_goes_to_dlq():
    dlq = InMemoryProducer()
    processor = make_processor(dlq)
    bad = EventEnvelope(event_type="audit.recorded", correlation_id="corr-bad-0001", producer="x", key="k",
                        payload={"service": "x"})  # bypasses new_event() validation on purpose
    with pytest.raises(NonRetryableError):
        handle_audit_recorded(bad, MessageContext("audit.recorded", "audit.recorded"))
    assert processor.process("audit.recorded", "k", bad.to_bytes()) is Outcome.DEAD_LETTERED
    assert dlq.messages[0].topic == "dlq.identity-service"
    assert AuditLog.objects.count() == 0


@pytest.mark.django_db
def test_chaos_fail_processing_triggers_retry(monkeypatch):
    from audit import consumers

    monkeypatch.setattr(consumers, "get_chaos",
                        lambda: Chaos("identity", client=FakeRedis({"chaos:identity:fail_processing": "1"})))
    retry = InMemoryProducer()
    env = audit_envelope()
    with pytest.raises(RetryableError):
        handle_audit_recorded(env, MessageContext("audit.recorded", "audit.recorded"))
    assert make_processor(retry).process("audit.recorded", env.key, env.to_bytes()) is Outcome.RETRIED
    assert retry.messages[0].topic == "retry.identity-service"
    assert AuditLog.objects.count() == 0


# ------------------------------------------------------------------------------------------------
# Append-only / Yalnızca eklemeli
# ------------------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_database_trigger_forbids_update_and_delete():
    handle_audit_recorded(audit_envelope(), MessageContext("audit.recorded", "audit.recorded"))
    row = AuditLog.objects.get()
    statements = [
        lambda: AuditLog.objects.filter(pk=row.pk).update(action="tampered"),
        lambda: AuditLog.objects.filter(pk=row.pk).delete(),
        lambda: connection.cursor().execute("UPDATE audit_logs SET outcome = 'DENIED'"),
        lambda: connection.cursor().execute("DELETE FROM audit_logs"),
    ]
    for statement in statements:
        with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
            statement()
    row.refresh_from_db()
    assert row.action == "payment.transfer.create"


@pytest.mark.django_db
def test_model_api_refuses_changes():
    handle_audit_recorded(audit_envelope(), MessageContext("audit.recorded", "audit.recorded"))
    row = AuditLog.objects.get()
    row.action = "tampered"
    with pytest.raises(AuditLogImmutableError):
        row.save()
    with pytest.raises(AuditLogImmutableError):
        row.delete()
    assert "payment-service" in str(row)


# ------------------------------------------------------------------------------------------------
# Query API / Sorgu API'si
# ------------------------------------------------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.parametrize(("role", "status"), [("AUDITOR", 200), ("ADMIN", 200), ("CUSTOMER", 403),
                                              ("OPERATOR", 403), ("FRAUD_ANALYST", 403)])
def test_audit_logs_rbac(client_for, role, status):
    client, _ = client_for(role)
    assert client.get(LOGS).status_code == status


@pytest.mark.django_db
def test_audit_logs_anonymous_401(api_client):
    assert api_client.get(LOGS).status_code == 401


@pytest.mark.django_db
def test_audit_logs_filters_search_dates_pagination_and_order(client_for):
    client, _ = client_for("AUDITOR")
    now = datetime.now(UTC)
    actor = str(uuid.uuid4())
    ctx = MessageContext("audit.recorded", "audit.recorded")
    envs = [
        audit_envelope(payload={"occurred_at": (now - timedelta(days=3)).isoformat(), "actor_id": actor,
                                "action": "account.freeze", "resource_type": "account", "service": "account-service",
                                "outcome": "DENIED"}, correlation_id="corr-old-000001"),
        audit_envelope(payload={"occurred_at": (now - timedelta(hours=1)).isoformat(), "actor_id": actor}),
        audit_envelope(payload={"occurred_at": now.isoformat()}),
    ]
    for env in envs:
        handle_audit_recorded(env, ctx)

    page = client.get(LOGS).json()
    assert set(page) == {"items", "page", "page_size", "total", "total_pages"}
    assert page["total"] == 3
    occurred = [item["occurred_at"] for item in page["items"]]
    assert occurred == sorted(occurred, reverse=True)  # newest first / en yeni önce
    item = page["items"][0]
    assert {"id", "occurred_at", "service", "actor_id", "actor_role", "action", "resource_type", "resource_id",
            "outcome", "ip", "correlation_id", "details"} <= set(item)

    def total(**params):
        response = client.get(LOGS, params)
        assert response.status_code == 200, response.json()
        return response.json()["total"]

    assert total(actor_id=actor) == 2
    assert total(action="account.freeze") == 1
    assert total(service="account-service") == 1
    assert total(outcome="DENIED") == 1
    assert total(resource_type="account") == 1
    assert total(resource_id=envs[2].payload["resource_id"]) == 1
    assert total(correlation_id="corr-old-000001") == 1
    assert total(search="freeze") == 1
    assert total(date_from=(now - timedelta(days=1)).isoformat()) == 2
    assert total(date_to=(now - timedelta(days=1)).isoformat()) == 1
    assert total(date_from=(now - timedelta(days=4)).date().isoformat()) == 3
    assert client.get(LOGS, {"page_size": 1, "page": 2}).json()["items"][0]["id"] == page["items"][1]["id"]
    assert client.get(LOGS, {"ordering": "occurred_at"}).json()["items"][0]["action"] == "account.freeze"

    assert client.get(LOGS, {"actor_id": "nope"}).status_code == 400
    assert client.get(LOGS, {"date_from": "yesterday"}).status_code == 400

    detail = client.get(f"{LOGS}/{page['items'][0]['id']}")
    assert detail.status_code == 200
    assert client.get(f"{LOGS}/{uuid.uuid4()}").status_code == 404


@pytest.mark.django_db
def test_end_to_end_identity_events_reach_the_audit_store(api_client, client_for):
    """register → outbox → relay → audit.recorded consumer → GET /audit/logs."""
    api_client.post("/api/v1/auth/register", {"email": "e2e@example.test", "password": STRONG_PASSWORD,
                                              "first_name": "End", "last_name": "ToEnd"},
                    format="json", HTTP_X_CORRELATION_ID="corr-e2e-000001")
    broker = relay_outbox_to_audit_store()
    topics = sorted({m.topic for m in broker.messages})
    assert topics == ["audit.recorded", "customer.registered"]
    assert broker.envelopes("customer.registered")[0].correlation_id == "corr-e2e-000001"

    client, _ = client_for("AUDITOR")
    items = client.get(LOGS, {"action": "auth.register"}).json()["items"]
    assert len(items) == 1
    assert items[0]["service"] == "identity-service"
    assert items[0]["correlation_id"] == "corr-e2e-000001"
    assert items[0]["outcome"] == "SUCCESS"

    # A second relay pass publishes nothing new and re-delivery stays idempotent.
    assert relay_outbox_to_audit_store().messages == []
    assert AuditLog.objects.filter(action="auth.register").count() == 1
