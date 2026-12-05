"""``notification.requested`` consumer against real PostgreSQL. / Gerçek PostgreSQL ile tüketici testleri."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from finflow_common.chaos import Chaos
from finflow_common.events import EventEnvelope
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from notification_service.consumers import NotificationConsumers
from notification_service.db import SessionLocal, messaging
from notification_service.models import Notification
from tests.conftest import FakeRedis
from tests.integration.helpers import notification_requested

pytestmark = pytest.mark.usefixtures("db")


def _consumers(chaos_values: dict[str, str] | None = None) -> NotificationConsumers:
    chaos = Chaos("notification", client=FakeRedis(chaos_values or {}), ttl_cache=0)
    return NotificationConsumers(SessionLocal, messaging, chaos=chaos)


def _rows() -> list[Notification]:
    with SessionLocal() as s:
        return list(s.execute(select(Notification).order_by(Notification.channel)).scalars())


def _outbox() -> list[EventEnvelope]:
    with SessionLocal() as s:
        rows = s.execute(select(messaging.OutboxMessage).order_by(messaging.OutboxMessage.id)).scalars().all()
        return [EventEnvelope.model_validate(r.payload) for r in rows]


def test_stores_in_app_and_email_rows_and_emits_notification_sent():
    customer = uuid.uuid4()
    env = notification_requested(customer, "PAYMENT_FAILED",
                                 params={"amount": "1234.5", "currency": "USD", "reason": "Insufficient funds",
                                         "email": "alice@example.test"})
    _consumers().handle_notification_requested(env)

    rows = _rows()
    assert [r.channel for r in rows] == ["EMAIL", "IN_APP"]
    email, in_app = rows
    assert in_app.status == "DELIVERED" and in_app.recipient is None
    assert email.status == "SENT" and email.recipient == "al***@example.test"
    for r in rows:
        assert r.customer_id == customer and r.event_id == env.event_id and r.template == "PAYMENT_FAILED"
        assert "1234.50 USD" in r.body and "1234.50 USD" in r.body_tr and "Sebep" in r.body_tr
        assert r.sent_at is not None and r.read_at is None
        assert r.params["email"] == "al***@example.test"  # PII masked at rest / saklanan veri maskeli

    events = _outbox()
    assert [e.event_type for e in events] == ["notification.sent", "notification.sent"]
    assert {e.payload["channel"] for e in events} == {"IN_APP", "EMAIL"}
    assert {e.payload["notification_id"] for e in events} == {str(r.id) for r in rows}
    for e in events:
        assert e.key == str(customer)
        assert e.causation_id == str(env.event_id)
        assert e.correlation_id == env.correlation_id
        assert e.producer == "notification-service"


def test_synthetic_masked_address_when_no_email_param():
    customer = uuid.uuid4()
    _consumers().handle_notification_requested(notification_requested(customer, channels=["EMAIL"]))
    [row] = _rows()
    assert row.recipient.endswith("@finflow.invalid") and "***" in row.recipient


def test_same_envelope_twice_is_idempotent():
    env = notification_requested()
    consumers = _consumers()
    consumers.handle_notification_requested(env)
    consumers.handle_notification_requested(env)
    assert len(_rows()) == 2
    assert len(_outbox()) == 2


def test_unique_event_channel_guards_even_without_inbox():
    """Natural key UNIQUE(event_id, channel) also protects a replay that bypasses the inbox."""
    from finflow_common.events.schemas import NotificationRequested
    from notification_service.services import notifications as service

    env = notification_requested()
    cmd = NotificationRequested.model_validate(env.payload)
    with SessionLocal.begin() as s:
        assert len(service.process_request(s, messaging, env, cmd)) == 2
    with SessionLocal.begin() as s:
        assert service.process_request(s, messaging, env, cmd) == []
    assert len(_rows()) == 2 and len(_outbox()) == 2


def test_new_event_id_with_same_payload_is_a_separate_notification():
    """Documented behaviour: idempotency is per event_id (the orchestrator emits one request per outcome).

    Belgelenen davranış: idempotency event_id bazındadır.
    """
    env = notification_requested()
    clone = EventEnvelope.model_validate({**env.model_dump(), "event_id": uuid.uuid4()})
    consumers = _consumers()
    consumers.handle_notification_requested(env)
    consumers.handle_notification_requested(clone)
    assert len(_rows()) == 4


def test_channels_are_normalised_and_unknown_ones_skipped():
    _consumers().handle_notification_requested(
        notification_requested(channels=["in_app", "IN_APP", "SMS"])
    )
    rows = _rows()
    assert [r.channel for r in rows] == ["IN_APP"]
    assert len(_outbox()) == 1


@pytest.mark.parametrize("fault", ["fail_processing", "unavailable"])
def test_chaos_raises_retryable_and_stores_nothing(fault):
    env = notification_requested()
    with pytest.raises(RetryableError):
        _consumers({f"chaos:notification:{fault}": "1"}).handle_notification_requested(env)
    assert _rows() == [] and _outbox() == []
    # once the fault clears the same message is processed normally / hata kalkınca normal işlenir
    _consumers().handle_notification_requested(env)
    assert len(_rows()) == 2


def test_unknown_template_is_non_retryable_and_rolls_back_inbox_claim():
    env = notification_requested(template="WELCOME")
    with pytest.raises(NonRetryableError):
        _consumers().handle_notification_requested(env)
    assert _rows() == []
    with SessionLocal() as s:
        assert s.execute(select(messaging.ProcessedEvent)).first() is None


def test_invalid_payload_is_non_retryable():
    env = notification_requested()
    broken = EventEnvelope.model_validate({**env.model_dump(), "payload": {"template": "PAYMENT_COMPLETED"}})
    with pytest.raises(NonRetryableError):
        _consumers().handle_notification_requested(broken)
