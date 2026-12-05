"""Worker wiring (no broker traffic: the consumer is created but never subscribed).

Worker bağlantıları (broker trafiği yok: tüketici oluşturulur ama abone olmaz).
"""

from __future__ import annotations

from fraud_service import worker
from fraud_service.consumers import TOPICS


def test_build_worker_registers_consumer_and_relay():
    built = worker.build_worker()
    names = [name for name, _ in built._targets]
    assert names == ["consumer", "outbox-relay"]
    assert set(TOPICS) == {"customer.registered", "account.created", "payment.requested", "payment.status_changed",
                           "fraud.commands"}
