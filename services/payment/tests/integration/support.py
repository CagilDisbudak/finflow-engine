"""Shared helpers for integration tests (real PostgreSQL). / Entegrasyon testleri için yardımcılar."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import uvicorn
from fastapi import FastAPI
from sqlalchemy import select

from finflow_common.auth.testing import make_token
from finflow_common.events import EventEnvelope, new_event
from finflow_common.events.schemas import PaymentStatus, PaymentType
from finflow_common.messaging.consumer import MessageContext
from payment_service.consumers import PaymentConsumers
from payment_service.db import SessionLocal, messaging
from payment_service.models import AccountDirectoryEntry, Payment, PaymentStatusHistory
from payment_service.repositories import AccountDirectoryRepository
from payment_service.services.lifecycle import PaymentLifecycle

OutboxMessage = messaging.OutboxMessage


def new_key() -> str:
    return f"key-{uuid.uuid4().hex}"


def headers(user_id: uuid.UUID, role: str = "CUSTOMER", key: str | None = None) -> dict[str, str]:
    result = {"Authorization": f"Bearer {make_token(user_id, role)}"}
    if key is not None:
        result["Idempotency-Key"] = key
    return result


@dataclass(frozen=True)
class SeededAccount:
    account_id: uuid.UUID
    customer_id: uuid.UUID
    account_number: str
    currency: str
    account_type: str
    status: str


def seed_account(customer_id: uuid.UUID | None = None, *, currency: str = "USD", account_type: str = "CHECKING",
                 status: str = "ACTIVE") -> SeededAccount:
    """Insert an account into the local projection (as ``account.created`` would). / Projeksiyona hesap ekler."""
    account = SeededAccount(uuid.uuid4(), customer_id or uuid.uuid4(), f"FF{uuid.uuid4().int % 10**16:016d}",
                            currency, account_type, status)
    with SessionLocal.begin() as session:
        AccountDirectoryRepository(session).upsert_created(
            account_id=account.account_id, customer_id=account.customer_id, account_number=account.account_number,
            currency=currency, account_type=account_type, status=status,
            created_at=datetime.now(UTC) - timedelta(days=1),
        )
    return account


def directory_entry(account_id: uuid.UUID) -> AccountDirectoryEntry | None:
    with SessionLocal() as session:
        return session.get(AccountDirectoryEntry, account_id)


def outbox_events(event_type: str | None = None, key: str | uuid.UUID | None = None) -> list[EventEnvelope]:
    with SessionLocal() as session:
        stmt = select(OutboxMessage).order_by(OutboxMessage.id)
        if event_type is not None:
            stmt = stmt.where(OutboxMessage.event_type == event_type)
        if key is not None:
            stmt = stmt.where(OutboxMessage.message_key == str(key))
        return [EventEnvelope.model_validate(row.payload) for row in session.execute(stmt).scalars()]


def event_types(key: str | uuid.UUID) -> list[str]:
    return [e.event_type for e in outbox_events(key=key)]


def load_payment(payment_id: uuid.UUID | str) -> Payment:
    with SessionLocal() as session:
        payment = session.get(Payment, uuid.UUID(str(payment_id)))
        assert payment is not None
        return payment


def history(payment_id: uuid.UUID | str) -> list[PaymentStatusHistory]:
    with SessionLocal() as session:
        stmt = (select(PaymentStatusHistory).where(PaymentStatusHistory.payment_id == uuid.UUID(str(payment_id)))
                .order_by(PaymentStatusHistory.id))
        return list(session.execute(stmt).scalars())


FORWARD_PATH = {
    PaymentType.DEPOSIT: ["VALIDATING", "FRAUD_CHECK", "PROCESSING", "COMPLETED"],
}
DEFAULT_PATH = ["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "COMPLETED"]


class FakeOrchestrator:
    """Sends ``payment.transition_status`` commands straight into the consumer handler.

    ``payment.transition_status`` komutlarını doğrudan tüketici işleyicisine gönderir.
    """

    def __init__(self) -> None:
        self.consumers = PaymentConsumers(SessionLocal, messaging, PaymentLifecycle(messaging))
        self.handlers = self.consumers.handlers()
        self.saga_id = uuid.uuid4()

    def command(self, payment_id: uuid.UUID | str, to_status: str, **fields: Any) -> EventEnvelope:
        payload = {"saga_id": self.saga_id, "payment_id": payment_id, "to_status": to_status, **fields}
        return new_event("payment.transition_status", payload, producer="orchestrator-service", key=str(payment_id))

    def deliver(self, envelope: EventEnvelope) -> None:
        self.handlers[envelope.event_type](envelope, MessageContext(topic="payment.commands",
                                                                    original_topic="payment.commands"))

    def send(self, payment_id: uuid.UUID | str, to_status: str, **fields: Any) -> EventEnvelope:
        envelope = self.command(payment_id, to_status, **fields)
        self.deliver(envelope)
        return envelope

    def advance(self, payment_id: uuid.UUID | str, *statuses: str) -> None:
        for status in statuses:
            self.send(payment_id, status)

    def complete(self, payment_id: uuid.UUID | str) -> None:
        payment = load_payment(payment_id)
        path = FORWARD_PATH.get(PaymentType(payment.payment_type), DEFAULT_PATH)
        current = path.index(payment.status) + 1 if payment.status in path else 0
        for status in path[current:]:
            fields = {"ledger_reference": f"PAY-{payment_id}"} if status == PaymentStatus.COMPLETED else {}
            self.send(payment_id, status, **fields)


@contextmanager
def live_server(app: FastAPI) -> Iterator[str]:
    """Run the app on a real uvicorn server on a random free port. / Uygulamayı gerçek uvicorn'da çalıştırır."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:  # pragma: no cover - environment problem
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
