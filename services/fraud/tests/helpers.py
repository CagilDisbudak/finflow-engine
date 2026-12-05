"""Test builders for events, commands and a scripted model. / Olay, komut ve sabit model üreticileri."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from finflow_common.events import EventEnvelope, new_event
from finflow_common.messaging.consumer import MessageContext

NOW = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)


def envelope(event_type: str, payload: dict[str, Any], key: str, *, producer: str = "test-producer",
             correlation_id: str | None = None) -> EventEnvelope:
    return new_event(event_type, payload, producer=producer, key=key,
                     correlation_id=correlation_id or f"corr-{uuid.uuid4()}")


def ctx(topic: str = "fraud.commands") -> MessageContext:
    return MessageContext(topic=topic, original_topic=topic)


def customer_registered(customer_id: uuid.UUID, at: datetime) -> EventEnvelope:
    return envelope("customer.registered", {"customer_id": customer_id, "registered_at": at}, str(customer_id),
                    producer="identity-service")


def account_created(account_id: uuid.UUID, customer_id: uuid.UUID, at: datetime, currency: str = "USD",
                    account_type: str = "CHECKING") -> EventEnvelope:
    return envelope("account.created", {
        "account_id": account_id, "customer_id": customer_id, "account_number": "FF12 3456 7890 1234 56",
        "account_type": account_type, "currency": currency, "created_at": at,
    }, str(account_id), producer="account-service")


def payment_requested(payment_id: uuid.UUID, *, initiator: uuid.UUID, source: uuid.UUID | None,
                      destination: uuid.UUID | None, amount: str, at: datetime, currency: str = "USD",
                      payment_type: str = "TRANSFER") -> EventEnvelope:
    return envelope("payment.requested", {
        "payment_id": payment_id, "payment_type": payment_type, "initiator_id": initiator,
        "source_account_id": source, "destination_account_id": destination, "amount": amount,
        "currency": currency, "requested_at": at,
    }, str(payment_id), producer="payment-service")


def status_changed(payment_id: uuid.UUID, to_status: str, *, initiator: uuid.UUID, source: uuid.UUID | None,
                   destination: uuid.UUID | None, amount: str, at: datetime, created_at: datetime | None = None,
                   currency: str = "USD", payment_type: str = "TRANSFER") -> EventEnvelope:
    return envelope("payment.status_changed", {
        "payment_id": payment_id, "payment_type": payment_type, "to_status": to_status, "initiator_id": initiator,
        "source_account_id": source, "destination_account_id": destination, "amount": amount,
        "currency": currency, "created_at": created_at, "changed_at": at,
    }, str(payment_id), producer="payment-service")


def evaluate_command(payment_id: uuid.UUID, *, initiator: uuid.UUID, source: uuid.UUID | None,
                     destination: uuid.UUID | None, amount: str, at: datetime, saga_id: uuid.UUID | None = None,
                     currency: str = "USD", payment_type: str = "TRANSFER",
                     correlation_id: str | None = None) -> EventEnvelope:
    return envelope("fraud.evaluate_payment", {
        "saga_id": saga_id or uuid.uuid4(), "payment_id": payment_id, "step": "FRAUD_CHECK",
        "payment_type": payment_type, "initiator_id": initiator, "source_account_id": source,
        "destination_account_id": destination, "amount": amount, "currency": currency, "requested_at": at,
    }, str(payment_id), producer="orchestrator-service", correlation_id=correlation_id)


def resend(env: EventEnvelope) -> EventEnvelope:
    """Same payload, new event id (saga timeout re-send). / Aynı içerik, yeni olay kimliği."""
    return env.model_copy(update={"event_id": uuid.uuid4()})


@dataclass
class FixedModel:
    """Scripted anomaly model returning a constant score. / Sabit skor döndüren model."""

    value: float = 0.0
    version: str = "test-model"
    metadata: dict[str, Any] = field(default_factory=dict)
    trained_at: str | None = None

    def score(self, features: dict[str, float]) -> float:
        return self.value


@dataclass
class World:
    """A customer with a source account and a third-party destination. / Test dünyası."""

    customer: uuid.UUID
    source: uuid.UUID
    destination: uuid.UUID
    other_customer: uuid.UUID


def build_world(handlers: dict, *, customer_age_days: float = 400, source_age_days: float = 400,
                destination_age_days: float = 400) -> World:
    world = World(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    handlers["customer.registered"](customer_registered(world.customer, NOW - timedelta(days=customer_age_days)),
                                    ctx("customer.registered"))
    handlers["account.created"](account_created(world.source, world.customer, NOW - timedelta(days=source_age_days)),
                                ctx("account.created"))
    handlers["account.created"](
        account_created(world.destination, world.other_customer, NOW - timedelta(days=destination_age_days)),
        ctx("account.created"))
    return world


def add_history(handlers: dict, world: World, *, count: int, amount: str, start: datetime, step: timedelta,
                final_status: str = "COMPLETED", destination: uuid.UUID | None = None) -> list[uuid.UUID]:
    """Prior payments (requested + final status) for the world's customer. / Geçmiş ödemeler."""
    ids = []
    dst = destination or world.destination
    for i in range(count):
        pid = uuid.uuid4()
        at = start + step * i
        handlers["payment.requested"](payment_requested(pid, initiator=world.customer, source=world.source,
                                                        destination=dst, amount=amount, at=at),
                                      ctx("payment.requested"))
        handlers["payment.status_changed"](status_changed(pid, final_status, initiator=world.customer,
                                                          source=world.source, destination=dst, amount=amount,
                                                          at=at + timedelta(seconds=5), created_at=at),
                                           ctx("payment.status_changed"))
        ids.append(pid)
    return ids
