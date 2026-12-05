"""Audit trail events (``audit.recorded``) – written through each service's outbox.

Denetim izi olayları – her servisin outbox'ı üzerinden yazılır ve identity servisinde saklanır.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from finflow_common.auth.principal import Principal
from finflow_common.events.envelope import EventEnvelope, new_event
from finflow_common.events.schemas import AuditOutcome
from finflow_common.masking import mask_mapping


def audit_event(
    *,
    service: str,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID | None = None,
    principal: Principal | None = None,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    details: dict[str, Any] | None = None,
    ip: str | None = None,
) -> EventEnvelope:
    audit_id = uuid.uuid4()
    return new_event(
        "audit.recorded",
        {
            "audit_id": audit_id,
            "service": service,
            "actor_id": principal.user_id if principal else None,
            "actor_role": str(principal.role) if principal else None,
            "action": action,
            "resource_type": resource_type,
            "resource_id": str(resource_id) if resource_id else None,
            "outcome": outcome,
            "ip": ip,
            "details": mask_mapping(details or {}),
            "occurred_at": datetime.now(UTC),
        },
        producer=service,
        key=str(resource_id or audit_id),
    )
