"""Request-scoped context (correlation id, causation id, actor). / İstek kapsamlı bağlam."""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Any

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
causation_id_var: ContextVar[str | None] = ContextVar("causation_id", default=None)
actor_var: ContextVar[dict[str, Any] | None] = ContextVar("actor", default=None)

CORRELATION_HEADER = "X-Correlation-ID"


def new_correlation_id() -> str:
    return str(uuid.uuid4())


def get_correlation_id() -> str:
    """Return the current correlation id, creating one if none is bound."""
    value = correlation_id_var.get()
    if not value:
        value = new_correlation_id()
        correlation_id_var.set(value)
    return value


def set_correlation_id(value: str | None) -> str:
    cid = sanitize_correlation_id(value) or new_correlation_id()
    correlation_id_var.set(cid)
    return cid


def sanitize_correlation_id(value: str | None) -> str | None:
    """Accept only short, safe correlation ids from clients (prevents log injection)."""
    if not value:
        return None
    value = value.strip()
    if 8 <= len(value) <= 64 and all(c.isalnum() or c in "-_." for c in value):
        return value
    return None
