"""Worker wiring: consumer loop + outbox relay share one stop event. / Worker bağlantıları."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime

from finflow_common.chaos import Chaos
from finflow_common.events import new_event
from finflow_common.messaging.consumer import InMemoryBus, Outcome
from finflow_common.messaging.producer import InMemoryProducer, envelope_message

from ledger_service.config import get_settings
from ledger_service.consumers import TOPICS
from ledger_service.worker import build_processor, build_worker


def test_build_worker_registers_consumer_and_relay():
    producers: dict[str, InMemoryProducer] = {}

    def factory(client_id: str) -> InMemoryProducer:
        producers[client_id] = InMemoryProducer()
        return producers[client_id]

    worker = build_worker(get_settings(), producer_factory=factory)
    assert [name for name, _ in worker._targets] == ["consumer", "outbox-relay", "fx-revaluation"]
    assert "ledger-service-outbox" in producers  # relay producer is created eagerly; consumer lazily

    # Run only the relay loop briefly and stop it through the shared event. / Relay döngüsü durdurulabilir.
    relay_loop = dict(worker._targets)["outbox-relay"]
    stop = threading.Event()
    t = threading.Thread(target=relay_loop, args=(stop,))
    t.start()
    stop.set()
    t.join(timeout=5)
    assert not t.is_alive()


def test_processor_end_to_end_through_in_memory_bus(session_factory):
    producer = InMemoryProducer()
    processor = build_processor(get_settings(), producer, Chaos("ledger", client=type("R", (), {
        "get": staticmethod(lambda key: None)})()))
    assert processor.group_id == "ledger-service" and processor.retry_topic == "retry.ledger-service"
    bus = InMemoryBus()
    bus.register(processor, TOPICS)
    account_id = uuid.uuid4()
    created = new_event("account.created", {
        "account_id": account_id, "customer_id": uuid.uuid4(), "account_number": "FF00", "account_type": "WALLET",
        "currency": "TRY", "created_at": datetime.now(UTC)}, producer="account-service", key=str(account_id))
    stats = bus.deliver([envelope_message("account.created", created)])
    assert stats == {Outcome.PROCESSED: 1}
