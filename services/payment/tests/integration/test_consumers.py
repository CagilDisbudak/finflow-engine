"""Kafka handlers: transition commands (inbox dedupe, no-op, out-of-order) and the account projection.

Kafka işleyicileri: durum komutları (tekilleştirme, etkisiz, sırasız) ve hesap projeksiyonu.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from finflow_common.events import new_event
from finflow_common.events.schemas import PaymentLifecycleEvent
from finflow_common.messaging.consumer import MessageContext, Outcome
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.messaging.producer import InMemoryProducer
from payment_service.config import get_settings
from payment_service.consumers import TOPICS, PaymentConsumers
from payment_service.db import SessionLocal, messaging
from payment_service.services.lifecycle import PaymentLifecycle
from payment_service.worker import build_processor
from tests.integration.support import (
    FakeOrchestrator,
    directory_entry,
    event_types,
    headers,
    history,
    load_payment,
    new_key,
    outbox_events,
    seed_account,
)

CTX = MessageContext(topic="payment.commands", original_topic="payment.commands")


def create_transfer(client: TestClient) -> str:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers",
                       json={"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
                             "amount": "75.00", "currency": "USD"},
                       headers=headers(src.customer_id, key=new_key()))
    return resp.json()["id"]


def processed_count() -> int:
    with SessionLocal() as session:
        return session.execute(select(func.count()).select_from(messaging.ProcessedEvent)).scalar_one()


def test_full_lifecycle_writes_history_and_events(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    orchestrator.send(pid, "VALIDATING", step="VALIDATE_ACCOUNTS")
    orchestrator.send(pid, "FRAUD_CHECK", step="FRAUD_CHECK")
    orchestrator.send(pid, "FUNDS_RESERVED", step="RESERVE_FUNDS")
    orchestrator.send(pid, "PROCESSING", step="POST_LEDGER")
    orchestrator.send(pid, "COMPLETED", step="COMPLETE", ledger_reference=f"PAY-{pid}")
    payment = load_payment(pid)
    assert payment.status == "COMPLETED" and payment.ledger_reference == f"PAY-{pid}"
    assert payment.completed_at is not None and payment.version == 6
    rows = history(pid)
    assert [(r.from_status, r.to_status) for r in rows] == [
        (None, "CREATED"), ("CREATED", "VALIDATING"), ("VALIDATING", "FRAUD_CHECK"),
        ("FRAUD_CHECK", "FUNDS_RESERVED"), ("FUNDS_RESERVED", "PROCESSING"), ("PROCESSING", "COMPLETED")]
    assert rows[-1].actor == f"orchestrator:{orchestrator.saga_id}" and rows[-1].saga_step == "COMPLETE"
    assert event_types(pid) == [
        "payment.status_changed", "payment.requested", "audit.recorded",
        "payment.status_changed",                       # → VALIDATING
        "payment.status_changed", "payment.validated",  # → FRAUD_CHECK
        "payment.status_changed",                       # → FUNDS_RESERVED
        "payment.status_changed",                       # → PROCESSING
        "payment.status_changed", "payment.completed",  # → COMPLETED
    ]
    completed = outbox_events("payment.completed")[0]
    parsed = PaymentLifecycleEvent.model_validate(completed.payload)
    assert parsed.ledger_reference == f"PAY-{pid}" and str(parsed.amount) == "75.00"
    assert parsed.from_status == "PROCESSING" and parsed.to_status == "COMPLETED"


def test_completed_without_ledger_reference_uses_the_convention(client: TestClient,
                                                                orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    orchestrator.advance(pid, "VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "COMPLETED")
    assert load_payment(pid).ledger_reference == f"PAY-{pid}"


def test_duplicate_delivery_is_skipped_by_the_inbox(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    envelope = orchestrator.command(pid, "VALIDATING")
    orchestrator.deliver(envelope)
    before = (len(history(pid)), len(outbox_events()))
    orchestrator.deliver(envelope)  # same event_id → inbox duplicate
    assert (len(history(pid)), len(outbox_events())) == before


def test_same_status_with_new_event_id_is_a_noop(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    orchestrator.send(pid, "VALIDATING")
    before = (len(history(pid)), len(outbox_events()), load_payment(pid).version)
    orchestrator.send(pid, "VALIDATING")  # re-sent command (identical payload, new event_id)
    assert (len(history(pid)), len(outbox_events()), load_payment(pid).version) == before
    assert processed_count() == 2  # both commands are recorded as processed


def test_out_of_order_command_is_retryable_and_rolls_back(client: TestClient,
                                                          orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    early = orchestrator.command(pid, "FRAUD_CHECK")
    with pytest.raises(RetryableError):
        orchestrator.deliver(early)
    assert load_payment(pid).status == "CREATED" and processed_count() == 0  # claim rolled back
    orchestrator.send(pid, "VALIDATING")
    orchestrator.deliver(early)  # the retried command now applies / yeniden deneme artık uygulanır
    assert load_payment(pid).status == "FRAUD_CHECK"


def test_out_of_order_goes_to_the_retry_topic_via_processor(client: TestClient,
                                                            orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    producer = InMemoryProducer()
    processor = build_processor(producer, get_settings())
    early = orchestrator.command(pid, "PROCESSING")
    outcome = processor.process("payment.commands", pid, early.to_bytes(), [])
    assert outcome is Outcome.RETRIED
    [retry] = producer.messages
    assert retry.topic == "retry.payment-service"
    assert dict(retry.headers)["x-original-topic"] == b"payment.commands"
    ok = processor.process("payment.commands", pid, orchestrator.command(pid, "VALIDATING").to_bytes(), [])
    assert ok is Outcome.PROCESSED and load_payment(pid).status == "VALIDATING"


def test_type_specific_transition(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    transfer = create_transfer(client)
    orchestrator.advance(transfer, "VALIDATING", "FRAUD_CHECK")
    with pytest.raises(RetryableError):
        orchestrator.send(transfer, "PROCESSING")  # transfers must reserve funds first
    acc = seed_account()
    dep = client.post("/api/v1/payments/deposits",
                      json={"account_id": str(acc.account_id), "amount": "5.00", "currency": "USD"},
                      headers=headers(acc.customer_id, key=new_key())).json()["id"]
    orchestrator.advance(dep, "VALIDATING", "FRAUD_CHECK", "PROCESSING", "COMPLETED")
    assert load_payment(dep).status == "COMPLETED"


@pytest.mark.parametrize(("path", "event", "terminal"), [
    (["VALIDATING"], "payment.rejected", "FAILED"),
    (["VALIDATING", "FRAUD_CHECK"], "payment.rejected", "FAILED"),
    (["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED"], "payment.failed", "FAILED"),
    (["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING"], "payment.failed", "FAILED"),
])
def test_failures_record_code_reason_and_specific_event(client: TestClient, orchestrator: FakeOrchestrator,
                                                        path: list[str], event: str, terminal: str) -> None:
    pid = create_transfer(client)
    orchestrator.advance(pid, *path)
    orchestrator.send(pid, terminal, reason_code="INSUFFICIENT_FUNDS", reason="Not enough money", step="FAIL")
    payment = load_payment(pid)
    assert payment.status == "FAILED" and payment.failure_code == "INSUFFICIENT_FUNDS"
    assert payment.failure_reason == "Not enough money"
    types = event_types(pid)
    assert types[-2:] == ["payment.status_changed", event]
    other = {"payment.rejected", "payment.failed"} - {event}
    assert not other & set(types)
    payload = outbox_events(event)[0].payload
    assert payload["reason_code"] == "INSUFFICIENT_FUNDS" and payload["from_status"] == path[-1]


def test_failure_without_code_gets_a_default(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    orchestrator.advance(pid, "VALIDATING", "FAILED")
    assert load_payment(pid).failure_code == "PAYMENT_FAILED"


def test_terminal_status_rejects_further_commands(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid = create_transfer(client)
    orchestrator.advance(pid, "VALIDATING", "FAILED")
    for status in ("VALIDATING", "COMPLETED", "CANCELLED"):
        with pytest.raises(RetryableError):
            orchestrator.send(pid, status)
    orchestrator.send(pid, "FAILED")  # same status → no-op, no error


def test_unknown_payment_is_non_retryable(orchestrator: FakeOrchestrator) -> None:
    with pytest.raises(NonRetryableError):
        orchestrator.send(uuid.uuid4(), "VALIDATING")
    producer = InMemoryProducer()
    processor = build_processor(producer, get_settings())
    env = orchestrator.command(uuid.uuid4(), "VALIDATING")
    assert processor.process("payment.commands", None, env.to_bytes(), []) is Outcome.DEAD_LETTERED
    assert producer.messages[0].topic == "dlq.payment-service"


class AlwaysOnChaos:
    enabled = True

    def __init__(self, fault: str) -> None:
        self.fault = fault

    def active(self, fault: str) -> bool:
        return fault == self.fault


@pytest.mark.parametrize("fault", ["unavailable", "fail_processing"])
def test_chaos_faults_make_consumers_retry(client: TestClient, fault: str) -> None:
    pid = create_transfer(client)
    handlers = PaymentConsumers(SessionLocal, messaging, PaymentLifecycle(messaging),
                                chaos=AlwaysOnChaos(fault)).handlers()  # type: ignore[arg-type]
    env = FakeOrchestrator().command(pid, "VALIDATING")
    with pytest.raises(RetryableError):
        handlers["payment.transition_status"](env, CTX)
    assert load_payment(pid).status == "CREATED"


# ------------------------------------------------------------------ account directory projection


def account_created(account_id: uuid.UUID, customer_id: uuid.UUID, *, status: str = "ACTIVE",
                    created_at: datetime | None = None, number: str = "FF12 3456 7890 1234 56"):
    return new_event("account.created", {
        "account_id": account_id, "customer_id": customer_id, "account_number": number,
        "account_type": "WALLET", "currency": "EUR", "status": status,
        "created_at": created_at or datetime.now(UTC)}, producer="account-service", key=str(account_id))


def status_changed(account_id: uuid.UUID, customer_id: uuid.UUID, to_status: str, at: datetime):
    return new_event("account.status_changed", {
        "account_id": account_id, "customer_id": customer_id, "from_status": "ACTIVE", "to_status": to_status,
        "changed_at": at}, producer="account-service", key=str(account_id))


@pytest.fixture
def handlers():
    return PaymentConsumers(SessionLocal, messaging, PaymentLifecycle(messaging)).handlers()


def test_account_created_and_status_changes_update_the_projection(handlers) -> None:
    account_id, customer_id = uuid.uuid4(), uuid.uuid4()
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    created = account_created(account_id, customer_id, created_at=t0)
    handlers["account.created"](created, CTX)
    handlers["account.created"](created, CTX)  # duplicate → skipped by the inbox
    entry = directory_entry(account_id)
    assert entry is not None and entry.account_number == "FF1234567890123456"
    assert (entry.currency, entry.account_type, entry.status, entry.source) == ("EUR", "WALLET", "ACTIVE", "EVENT")
    handlers["account.status_changed"](status_changed(account_id, customer_id, "FROZEN", t0 + timedelta(minutes=5)),
                                       CTX)
    assert directory_entry(account_id).status == "FROZEN"
    # Stale event (older than the stored status) is ignored. / Eski olay yok sayılır.
    handlers["account.status_changed"](status_changed(account_id, customer_id, "ACTIVE", t0 + timedelta(minutes=1)),
                                       CTX)
    assert directory_entry(account_id).status == "FROZEN"
    # A replayed / late account.created does not resurrect the old status. / Geç gelen olay durumu geri almaz.
    handlers["account.created"](account_created(account_id, customer_id, created_at=t0), CTX)
    assert directory_entry(account_id).status == "FROZEN"


def test_status_change_before_creation_is_retryable(handlers) -> None:
    account_id, customer_id = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(RetryableError):
        handlers["account.status_changed"](status_changed(account_id, customer_id, "CLOSED", datetime.now(UTC)), CTX)
    assert directory_entry(account_id) is None and processed_count() == 0


def test_event_sourced_row_replaces_api_cache_status_only_when_newer(handlers) -> None:
    from payment_service.repositories import AccountDirectoryRepository

    account_id, customer_id = uuid.uuid4(), uuid.uuid4()
    with SessionLocal.begin() as session:
        AccountDirectoryRepository(session).cache_from_api(
            account_id=account_id, customer_id=customer_id, account_number="FF1234567890123499", currency="EUR",
            account_type="WALLET", status="FROZEN")
    handlers["account.created"](account_created(account_id, customer_id, created_at=datetime.now(UTC)
                                                - timedelta(days=1), number="FF1234567890123499"), CTX)
    entry = directory_entry(account_id)
    assert entry.status == "FROZEN" and entry.source == "EVENT"


def test_worker_wiring(handlers) -> None:
    from payment_service.worker import build_worker

    assert set(handlers) == {"payment.transition_status", "account.created", "account.status_changed"}
    assert TOPICS == ["payment.commands", "account.created", "account.status_changed"]
    worker = build_worker(producer_factory=lambda client_id: InMemoryProducer())
    assert [name for name, _ in worker._targets] == ["kafka-consumer", "outbox-relay"]


def test_outbox_relay_publishes_payment_events(client: TestClient) -> None:
    from finflow_common.outbox.sqlalchemy import OutboxRelay

    pid = create_transfer(client)
    producer = InMemoryProducer()
    assert OutboxRelay(SessionLocal, messaging, producer).run_once() == 3
    assert [m.topic for m in producer.messages] == ["payment.status_changed", "payment.requested", "audit.recorded"]
    assert all(m.key == pid for m in producer.messages)
