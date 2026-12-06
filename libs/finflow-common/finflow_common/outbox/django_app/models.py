"""Outbox / inbox models (Django). / Outbox ve inbox modelleri."""

from __future__ import annotations

from django.db import models
from django.db.models import Q


class OutboxMessage(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        PUBLISHED = "PUBLISHED"
        FAILED = "FAILED"
        DISCARDED = "DISCARDED"  # operator decided the event is superseded / operatör: artık gereksiz

    id = models.BigAutoField(primary_key=True)
    event_id = models.UUIDField(unique=True)
    topic = models.CharField(max_length=200)
    message_key = models.CharField(max_length=200)
    event_type = models.CharField(max_length=100, db_index=True)
    payload = models.JSONField()
    headers = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.IntegerField(default=0)
    last_error = models.TextField(null=True, blank=True)
    available_at = models.DateTimeField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "outbox_messages"
        indexes = [
            models.Index(fields=["available_at", "id"], name="ix_outbox_pending", condition=Q(status="PENDING")),
        ]


class ProcessedEvent(models.Model):
    id = models.BigAutoField(primary_key=True)
    consumer = models.CharField(max_length=100)
    event_id = models.UUIDField()
    event_type = models.CharField(max_length=100)
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "processed_events"
        constraints = [
            models.UniqueConstraint(fields=["consumer", "event_id"], name="uq_processed_consumer_event"),
        ]
