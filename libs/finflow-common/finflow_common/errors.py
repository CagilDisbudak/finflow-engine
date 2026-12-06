"""Standardised API errors shared by every service. / Tüm servislerde ortak API hata modeli.

Response body / Yanıt gövdesi::

    {"error": {"code": "INSUFFICIENT_FUNDS", "message": "...", "details": {}, "correlation_id": "..."}}
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from finflow_common.context import get_correlation_id


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    TOKEN_INVALID = "TOKEN_INVALID"
    TOKEN_EXPIRED = "TOKEN_EXPIRED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    IDEMPOTENCY_KEY_REQUIRED = "IDEMPOTENCY_KEY_REQUIRED"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    PAYMENT_NOT_CANCELLABLE = "PAYMENT_NOT_CANCELLABLE"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    FX_QUOTE_REQUIRED = "FX_QUOTE_REQUIRED"
    FX_QUOTE_INVALID = "FX_QUOTE_INVALID"
    FX_QUOTE_EXPIRED = "FX_QUOTE_EXPIRED"
    ACCOUNT_NOT_ACTIVE = "ACCOUNT_NOT_ACTIVE"
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    REFUND_EXCEEDS_ORIGINAL = "REFUND_EXCEEDS_ORIGINAL"
    BUSINESS_RULE_VIOLATION = "BUSINESS_RULE_VIOLATION"
    RATE_LIMITED = "RATE_LIMITED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    INTERNAL_ERROR = "INTERNAL_ERROR"


DEFAULT_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 400,
    ErrorCode.AUTHENTICATION_REQUIRED: 401,
    ErrorCode.TOKEN_INVALID: 401,
    ErrorCode.TOKEN_EXPIRED: 401,
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.PERMISSION_DENIED: 403,
    ErrorCode.ACCOUNT_LOCKED: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.IDEMPOTENCY_KEY_REUSED: 409,
    ErrorCode.INVALID_STATE_TRANSITION: 409,
    ErrorCode.PAYMENT_NOT_CANCELLABLE: 409,
    ErrorCode.CURRENCY_MISMATCH: 422,
    ErrorCode.FX_QUOTE_REQUIRED: 422,
    ErrorCode.FX_QUOTE_INVALID: 422,
    ErrorCode.FX_QUOTE_EXPIRED: 422,
    ErrorCode.ACCOUNT_NOT_ACTIVE: 422,
    ErrorCode.INSUFFICIENT_FUNDS: 422,
    ErrorCode.REFUND_EXCEEDS_ORIGINAL: 422,
    ErrorCode.BUSINESS_RULE_VIOLATION: 422,
    ErrorCode.IDEMPOTENCY_KEY_REQUIRED: 428,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.SERVICE_UNAVAILABLE: 503,
    ErrorCode.CIRCUIT_OPEN: 503,
}


class ApiError(Exception):
    """Domain/API exception rendered into the standard error body. / Standart hata gövdesine çevrilir."""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        *,
        status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = ErrorCode(code) if code in ErrorCode.__members__.values() else code
        self.message = message
        self.status = status or DEFAULT_STATUS.get(self.code, 400)  # type: ignore[call-overload]
        self.details = details or {}

    def to_body(self) -> dict[str, Any]:
        return error_body(str(self.code), self.message, self.details)


def error_body(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "correlation_id": get_correlation_id(),
        }
    }


class NotFound(ApiError):
    def __init__(self, resource: str = "Resource") -> None:
        super().__init__(ErrorCode.NOT_FOUND, f"{resource} not found")


class PermissionDenied(ApiError):
    def __init__(self, message: str = "You do not have permission to perform this action") -> None:
        super().__init__(ErrorCode.PERMISSION_DENIED, message)
