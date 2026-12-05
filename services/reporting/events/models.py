"""Event log: every consumed Kafka message (incl. DLQ) with its Kafka coordinates.

Olay günlüğü: tüketilen her Kafka mesajı (DLQ dahil) ve Kafka koordinatları.
"""

from __future__ import annotations

from django.db import models


class EventLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    event_id = models.UUIDField()
    topic = models.CharField(max_length=200)
    partition = models.IntegerField(null=True, blank=True)
    offset = models.BigIntegerField(null=True, blank=True)
    event_type = models.CharField(max_length=100)
    schema_version = models.IntegerField(default=1)
    key = models.CharField(max_length=200, blank=True, default="")
    correlation_id = models.CharField(max_length=100, blank=True, default="")
    causation_id = models.CharField(max_length=100, null=True, blank=True)
    producer = models.CharField(max_length=100, blank=True, default="")
    occurred_at = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)
    payload = models.JSONField(default=dict)
    headers = models.JSONField(default=dict)
    # DLQ metadata (x-original-topic, x-error, ...) / DLQ meta verisi
    is_dlq = models.BooleanField(default=False)
    original_topic = models.CharField(max_length=200, null=True, blank=True)
    error = models.TextField(null=True, blank=True)
    consumer_group = models.CharField(max_length=100, null=True, blank=True)
    attempt = models.IntegerField(null=True, blank=True)
    raw_value = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "event_log"
        ordering = ["-occurred_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["topic", "event_id"], name="uq_event_log_topic_event"),
        ]
        indexes = [
            models.Index(fields=["event_id"], name="ix_event_log_event_id"),
            models.Index(fields=["correlation_id"], name="ix_event_log_correlation"),
            models.Index(fields=["occurred_at"], name="ix_event_log_occurred"),
            models.Index(fields=["received_at"], name="ix_event_log_received"),
            models.Index(fields=["topic", "occurred_at"], name="ix_event_log_topic_time"),
            models.Index(fields=["event_type", "occurred_at"], name="ix_event_log_type_time"),
            models.Index(fields=["key"], name="ix_event_log_key"),
        ]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.topic}:{self.event_type}:{self.event_id}"

    def envelope(self) -> dict:
        """Reconstruct the JSON envelope. / JSON zarfını yeniden oluşturur."""
        return {
            "event_id": str(self.event_id),
            "event_type": self.event_type,
            "schema_version": self.schema_version,
            "occurred_at": self.occurred_at.isoformat().replace("+00:00", "Z") if self.occurred_at else None,
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "producer": self.producer,
            "key": self.key,
            "payload": self.payload,
        }
