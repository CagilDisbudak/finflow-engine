"""Prometheus metrics shared across services. / Servisler arası ortak Prometheus metrikleri."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS = Counter("finflow_http_requests_total", "HTTP requests", ["service", "method", "route", "status"])
HTTP_LATENCY = Histogram(
    "finflow_http_request_duration_seconds",
    "HTTP request latency",
    ["service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
KAFKA_CONSUMED = Counter(
    "finflow_kafka_messages_consumed_total", "Kafka messages handled", ["service", "topic", "event_type", "outcome"]
)
KAFKA_HANDLER_LATENCY = Histogram(
    "finflow_kafka_handler_duration_seconds", "Kafka handler latency", ["service", "event_type"]
)
KAFKA_PUBLISHED = Counter("finflow_kafka_messages_published_total", "Messages published", ["service", "topic"])
KAFKA_DUPLICATES = Counter(
    "finflow_kafka_duplicates_skipped_total", "Duplicate events skipped by the inbox", ["service", "event_type"]
)
OUTBOX_PENDING = Gauge("finflow_outbox_pending_messages", "Unpublished outbox rows", ["service"])
OUTBOX_PUBLISH_FAILURES = Counter("finflow_outbox_publish_failures_total", "Outbox publish failures", ["service"])
CIRCUIT_STATE = Gauge("finflow_circuit_breaker_open", "1 when the circuit is open", ["service", "target"])
PAYMENTS = Counter("finflow_payments_total", "Payments by type and terminal status", ["type", "status"])
SAGAS_ACTIVE = Gauge("finflow_sagas_active", "Active sagas by status", ["status"])
LEDGER_POSTINGS = Counter("finflow_ledger_postings_total", "Ledger postings", ["entry_type", "outcome"])
FRAUD_ASSESSMENTS = Counter("finflow_fraud_assessments_total", "Fraud assessments", ["risk_level", "decision"])


def render_latest() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
