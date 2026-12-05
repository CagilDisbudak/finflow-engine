"""Worker wiring without Kafka: consumer loop, recovery loop and outbox relay are registered.

Kafka olmadan worker kurulumu: tüketici, kurtarma döngüsü ve outbox relay kayıtlıdır.
"""

from __future__ import annotations

from finflow_common.messaging.producer import InMemoryProducer

from orchestrator_service.config import OrchestratorSettings
from orchestrator_service.worker import build_worker


def test_build_worker_registers_all_loops():
    created = []

    def factory(client_id):
        created.append(client_id)
        return InMemoryProducer()

    worker = build_worker(OrchestratorSettings(), producer_factory=factory)
    assert [name for name, _ in worker._targets] == ["consumer", "saga-recovery", "outbox-relay"]
    assert "orchestrator-outbox" in created
