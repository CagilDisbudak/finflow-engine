"""Opt-in round trip through a real broker: outbox relay → Kafka → consumer runner → ``audit_logs``.

Gerçek broker üzerinden uçtan uca: outbox relay → Kafka → tüketici → ``audit_logs``.
Run with / Çalıştırma: ``pytest -m kafka`` (needs Kafka on ``KAFKA_BOOTSTRAP_SERVERS``, default localhost:19094).
"""

from __future__ import annotations

import threading
import time
import uuid

import pytest
from django.conf import settings
from django.db import connections, transaction
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer
from finflow_common.outbox.django_app.models import OutboxMessage
from finflow_common.outbox.django_app.services import DjangoOutboxRelay

from audit.consumers import AUDIT_TOPICS, handle_audit_recorded
from audit.models import AuditLog
from audit.services import emit_audit

pytestmark = [pytest.mark.kafka, pytest.mark.django_db(transaction=True)]


def test_audit_event_round_trip_through_kafka():
    marker = f"it-{uuid.uuid4().hex[:12]}"
    with transaction.atomic():
        envelope = emit_audit(action="test.kafka_roundtrip", resource_type="integration_test", resource_id=marker)
    audit_id = envelope.payload["audit_id"]

    relay = DjangoOutboxRelay(KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id="identity-it"),
                              "identity-service")
    assert relay.run_once() == 1
    assert OutboxMessage.objects.get(event_id=envelope.event_id).status == "PUBLISHED"

    def only_ours(env, ctx):  # other services' history on the shared topic is ignored
        if env.payload.get("audit_id") == audit_id:
            handle_audit_recorded(env, ctx)

    group = f"identity-service-it-{uuid.uuid4().hex[:8]}"
    # Workers wait until their retry topic exists (kafka-init / Strimzi create it in real deployments).
    # Worker'lar retry topic'i var olana kadar bekler.
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS})
    admin.create_topics([NewTopic(f"retry.{group}", num_partitions=1, replication_factor=1)])[
        f"retry.{group}"].result(timeout=10)
    processor = MessageProcessor(service="identity-service", group_id=group, handlers={"audit.recorded": only_ours},
                                 producer=KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id=group))
    runner = KafkaConsumerRunner(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS, group_id=group,
                                 topics=list(AUDIT_TOPICS), processor=processor, poll_timeout=0.5)

    def run() -> None:
        try:
            runner.run()
        finally:
            connections.close_all()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and not AuditLog.objects.filter(pk=audit_id).exists():
            time.sleep(0.5)
    finally:
        runner.stop_event.set()
        thread.join(timeout=20)

    row = AuditLog.objects.get(pk=audit_id)
    assert row.resource_id == marker
    assert row.service == "identity-service"
