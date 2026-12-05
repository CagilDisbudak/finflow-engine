"""Sensitive data masking for logs and API output. / Hassas veri maskeleme."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "new_password",
        "old_password",
        "token",
        "access",
        "refresh",
        "access_token",
        "refresh_token",
        "authorization",
        "secret",
        "api_key",
        "x-internal-token",
        "cookie",
        "national_id",
        "private_key",
    }
)
PARTIAL_KEYS = frozenset({"account_number", "iban", "phone", "email"})
_EMAIL_RE = re.compile(r"^([^@]{1,2})[^@]*(@.*)$")


def mask_account_number(value: str | None) -> str | None:
    if not value:
        return value
    digits = value.replace(" ", "")
    return ("*" * max(len(digits) - 4, 0)) + digits[-4:]


def mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return value
    return _EMAIL_RE.sub(lambda m: m.group(1) + "***" + m.group(2), value)


def mask_phone(value: str | None) -> str | None:
    if not value:
        return value
    return ("*" * max(len(value) - 2, 0)) + value[-2:]


def mask_value(key: str, value: Any) -> Any:
    lowered = key.lower()
    if lowered in SENSITIVE_KEYS:
        return "***"
    if lowered in PARTIAL_KEYS and isinstance(value, str):
        if lowered == "email":
            return mask_email(value)
        if lowered == "phone":
            return mask_phone(value)
        return mask_account_number(value)
    return value


def mask_mapping(data: Any, _depth: int = 0) -> Any:
    """Recursively mask sensitive keys in dicts/lists (returns a copy)."""
    if _depth > 8:
        return data
    if isinstance(data, Mapping):
        return {k: mask_mapping(mask_value(str(k), v), _depth + 1) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask_mapping(v, _depth + 1) for v in data]
    return data
