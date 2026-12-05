"""Append-only audit log store (payload of ``audit.recorded``).

Yalnızca eklemeli denetim kaydı deposu (``audit.recorded`` içeriği).

Immutability is enforced in the database by a ``BEFORE UPDATE OR DELETE`` trigger (migration 0002) and,
as a convenience, by the model API. / Değiştirilemezlik veritabanında tetikleyiciyle zorunlu kılınır.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.db import models
from django.utils import timezone
from finflow_common.events.schemas import AuditOutcome


class AuditLogImmutableError(Exception):
    """Raised when code tries to modify or delete an audit record. / Denetim kaydı değiştirilemez."""


class AuditLog(models.Model):
    class Outcome(models.TextChoices):
        SUCCESS = AuditOutcome.SUCCESS.value
        DENIED = AuditOutcome.DENIED.value
        FAILURE = AuditOutcome.FAILURE.value

    # Primary key = payload ``audit_id`` → natural idempotency key in addition to the inbox.
    # Birincil anahtar = ``audit_id`` → inbox'a ek olarak doğal tekillik anahtarı.
    id = models.UUIDField(primary_key=True, editable=False)
    event_id = models.UUIDField(unique=True, editable=False)
    occurred_at = models.DateTimeField()
    recorded_at = models.DateTimeField(default=timezone.now)
    service = models.CharField(max_length=100)
    actor_id = models.UUIDField(null=True, blank=True)
    actor_role = models.CharField(max_length=32, null=True, blank=True)  # noqa: DJ001 - mirrors event payload
    action = models.CharField(max_length=150)
    resource_type = models.CharField(max_length=100)
    resource_id = models.CharField(max_length=200, null=True, blank=True)  # noqa: DJ001 - mirrors event payload
    outcome = models.CharField(max_length=16, choices=Outcome.choices, default=Outcome.SUCCESS)
    ip = models.GenericIPAddressField(null=True, blank=True)
    correlation_id = models.CharField(max_length=128, blank=True, default="")
    causation_id = models.CharField(max_length=128, blank=True, default="")
    producer = models.CharField(max_length=100, blank=True, default="")
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "audit_logs"
        ordering = ("-occurred_at", "id")
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["-occurred_at"], name="ix_audit_occurred_at"),
            models.Index(fields=["actor_id", "-occurred_at"], name="ix_audit_actor"),
            models.Index(fields=["action", "-occurred_at"], name="ix_audit_action"),
            models.Index(fields=["correlation_id"], name="ix_audit_correlation"),
            models.Index(fields=["resource_type", "resource_id"], name="ix_audit_resource"),
            models.Index(fields=["service", "-occurred_at"], name="ix_audit_service"),
        ]

    def __str__(self) -> str:
        return f"{self.occurred_at:%Y-%m-%dT%H:%M:%S} {self.service} {self.action} {self.outcome}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise AuditLogImmutableError("Audit log records are append-only")
        kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        raise AuditLogImmutableError("Audit log records are append-only")
