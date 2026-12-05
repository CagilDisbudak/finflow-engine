"""Integration test helpers. / Entegrasyon testi yardımcıları."""

from __future__ import annotations

import uuid
from typing import Any

from finflow_common.events import EventEnvelope, new_event


def notification_requested(
    customer_id: uuid.UUID | None = None,
    template: str = "PAYMENT_COMPLETED",
    *,
    channels: list[str] | None = None,
    params: dict[str, Any] | None = None,
    payment_id: uuid.UUID | None = None,
) -> EventEnvelope:
    customer_id = customer_id or uuid.uuid4()
    return new_event(
        "notification.requested",
        {
            "customer_id": customer_id,
            "template": template,
            "payment_id": payment_id or uuid.uuid4(),
            "channels": channels if channels is not None else ["IN_APP", "EMAIL"],
            "params": params if params is not None else {"amount": "200.00", "currency": "USD"},
        },
        producer="orchestrator-service",
        key=str(customer_id),
        correlation_id="corr-test-0001",
    )
