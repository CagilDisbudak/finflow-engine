"""Audit application services: emit identity's own audit events and store consumed ones.

Denetim uygulama servisleri: identity'nin kendi denetim olaylarını yayımlar ve tüketilenleri saklar.

Identity's own events take the same path as every other service: outbox → Kafka ``audit.recorded`` →
consumer → ``audit_logs`` (no direct insert, so there is exactly one write path).
Identity'nin olayları da diğer servislerle aynı yolu izler: outbox → Kafka → tüketici → ``audit_logs``.
"""

from __future__ import annotations

import ipaddress
import uuid
from typing import Any

from django.conf import settings
from django.db import connection
from django.utils import timezone
from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import AuditOutcome, AuditRecorded, Role
from finflow_common.masking import mask_mapping
from finflow_common.outbox.django_app.services import add_to_outbox

from audit.models import AuditLog


def principal_for(user: Any) -> Principal | None:
    if user is None:
        return None
    if isinstance(user, Principal):
        return user
    return Principal(user_id=user.id, role=Role(user.role), email=user.email)


def emit_audit(
    *,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID | None = None,
    actor: Any = None,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    details: dict[str, Any] | None = None,
    ip: str | None = None,
) -> EventEnvelope:
    """Stage an ``audit.recorded`` event in the caller's transaction (details are masked).

    Olayı çağıranın işlemine ekler; ayrıntılar maskelenir. Must run inside ``transaction.atomic()`` so the
    audit record commits (or rolls back) together with the business change.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("emit_audit must be called inside transaction.atomic()")
    envelope = audit_event(
        service=settings.SERVICE_NAME,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        principal=principal_for(actor),
        outcome=outcome,
        details=details,
        ip=ip,
    )
    add_to_outbox(envelope)
    return envelope


def _clean_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _clip(value: str | None, limit: int) -> str | None:
    return value[:limit] if value is not None else None


def record_audit(envelope: EventEnvelope, payload: AuditRecorded) -> None:
    """Insert one audit row; duplicates by ``audit_id``/``event_id`` are ignored (``ON CONFLICT DO NOTHING``).

    Bir denetim satırı ekler; aynı ``audit_id``/``event_id`` ile gelen kopyalar yok sayılır.
    Details are masked again on ingest (defence in depth for producers that forgot to mask).
    """
    row = AuditLog(
        id=payload.audit_id,
        event_id=envelope.event_id,
        occurred_at=payload.occurred_at,
        recorded_at=timezone.now(),
        service=_clip(payload.service, 100) or "",
        actor_id=payload.actor_id,
        actor_role=_clip(payload.actor_role, 32),
        action=_clip(payload.action, 150) or "",
        resource_type=_clip(payload.resource_type, 100) or "",
        resource_id=_clip(payload.resource_id, 200),
        outcome=payload.outcome.value,
        ip=_clean_ip(payload.ip),
        correlation_id=_clip(envelope.correlation_id, 128) or "",
        causation_id=_clip(envelope.causation_id, 128) or "",
        producer=_clip(envelope.producer, 100) or "",
        details=mask_mapping(payload.details or {}),
    )
    AuditLog.objects.bulk_create([row], ignore_conflicts=True)
