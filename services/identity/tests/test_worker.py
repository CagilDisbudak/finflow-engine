"""Worker wiring: relay loop, consumer construction, ``run_worker`` command, ``emit_audit`` guard.

Worker bağlantıları: relay döngüsü, tüketici kurulumu, ``run_worker`` komutu, ``emit_audit`` koruması.
"""

from __future__ import annotations

import threading

import pytest
from django.core.management import call_command
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.django_app.models import OutboxMessage
from finflow_common.outbox.django_app.services import DjangoOutboxRelay

from audit.management.commands import run_worker
from audit.services import emit_audit


class _StopAfter(threading.Event):
    """Stop event that trips itself after ``n`` waits (keeps the loop test bounded)."""

    def __init__(self, n: int) -> None:
        super().__init__()
        self.remaining = n

    def wait(self, timeout: float | None = None) -> bool:
        self.remaining -= 1
        if self.remaining <= 0:
            self.set()
        return self.is_set()


@pytest.mark.django_db
def test_relay_loop_publishes_pending_rows():
    from django.db import transaction

    with transaction.atomic():
        emit_audit(action="test.action", resource_type="test", resource_id="r-1")
    broker = InMemoryProducer()
    # Connection recycling is disabled inside the test transaction. / Test işleminde bağlantı yenileme kapalı.
    loop = run_worker.relay_loop(DjangoOutboxRelay(broker, "identity-service"), interval=0,
                                 recycle_connections=lambda: None)
    loop(_StopAfter(1))
    assert [m.topic for m in broker.messages] == ["audit.recorded"]
    assert OutboxMessage.objects.get().status == "PUBLISHED"


def test_relay_loop_survives_errors():
    class Broken:
        service = "identity-service"

        def run_once(self) -> int:
            raise RuntimeError("db down")

    run_worker.relay_loop(Broken(), interval=0, recycle_connections=lambda: None)(_StopAfter(2))  # no crash


def test_emit_audit_requires_a_transaction():
    with pytest.raises(RuntimeError, match=r"transaction\.atomic"):
        emit_audit(action="x", resource_type="y")


@pytest.mark.django_db
def test_wrapped_handlers_and_processor_configuration(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(run_worker, "close_old_connections", lambda: calls.append("recycled"))
    wrapped = run_worker.with_fresh_connection(lambda env, ctx: calls.append("handled"))
    wrapped(None, None)
    assert calls == ["recycled", "handled"]
    processor = run_worker.build_processor()
    assert processor.group_id == "identity-service"
    assert processor.retry_topic == "retry.identity-service"
    assert processor.dlq_topic == "dlq.identity-service"
    assert set(processor.handlers) == {"audit.recorded"}


def test_consumer_runner_subscribes_to_audit_and_retry_topics():
    runner = run_worker.build_consumer_runner()
    try:
        assert runner.topics == ["audit.recorded", "retry.identity-service"]
        assert runner.processor.group_id == "identity-service"
    finally:
        runner._consumer.close()


def test_run_worker_command_registers_both_loops(monkeypatch):
    started: dict[str, list[str]] = {}

    def fake_run(self, metrics_port=None):
        started["loops"] = [name for name, _ in self._targets]

    monkeypatch.setattr(run_worker.Worker, "run", fake_run)
    call_command("run_worker")
    assert started["loops"] == ["audit-consumer", "outbox-relay"]
