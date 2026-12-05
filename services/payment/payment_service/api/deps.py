"""FastAPI dependencies: authentication, roles, Idempotency-Key, services. / FastAPI bağımlılıkları.

Dependency order matters: authentication (401) → role (403) → ``Idempotency-Key`` (428) → body (400).
Bağımlılık sırası önemlidir: kimlik (401) → rol (403) → anahtar (428) → gövde (400).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Header, Request
from pydantic import BaseModel

from finflow_common.auth.principal import Principal
from finflow_common.auth.tokens import TokenVerifier
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import internal_token_dependency, principal_dependency, require_roles
from payment_service.config import get_settings
from payment_service.domain.idempotency import (
    IDEMPOTENCY_HEADER,
    InvalidIdempotencyKey,
    request_fingerprint,
    validate_idempotency_key,
)
from payment_service.services.idempotency import IdempotencyScope
from payment_service.services.internal_queries import InternalQueries
from payment_service.services.payments import PaymentApplicationService, RequestContext


@lru_cache(maxsize=1)
def get_verifier() -> TokenVerifier:
    settings = get_settings()
    if settings.jwt_public_key:
        return TokenVerifier(public_key=settings.jwt_public_key, issuer=settings.jwt_issuer,
                             audience=settings.jwt_audience)
    return TokenVerifier(jwks_url=settings.jwks_url, issuer=settings.jwt_issuer, audience=settings.jwt_audience)


get_principal = principal_dependency(get_verifier)
customer_principal = require_roles(get_principal, Role.CUSTOMER)
deposit_principal = require_roles(get_principal, Role.CUSTOMER, Role.OPERATOR, Role.ADMIN)
operator_principal = require_roles(get_principal, Role.OPERATOR, Role.ADMIN)
internal_auth = internal_token_dependency(lambda: get_settings().internal_api_token)


def idempotency_key(idempotency_key: Annotated[str | None, Header()] = None) -> str:
    """Required on money-moving POSTs: missing → 428, malformed → 400. / Zorunlu başlık."""
    if not idempotency_key:
        raise ApiError(ErrorCode.IDEMPOTENCY_KEY_REQUIRED, f"{IDEMPOTENCY_HEADER} header is required")
    try:
        return validate_idempotency_key(idempotency_key)
    except InvalidIdempotencyKey as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc), details={"header": IDEMPOTENCY_HEADER}) from exc


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or None
    return request.client.host if request.client else None


def request_context(request: Request, principal: Principal) -> RequestContext:
    return RequestContext(principal=principal, ip=client_ip(request))


def build_scope(request: Request, principal: Principal, key: str, operation: str, body: BaseModel) -> IdempotencyScope:
    """Scope (user, operation, key) + fingerprint of ``{method, route template, normalised body}``."""
    route = request.scope.get("route")
    template = getattr(route, "path", request.url.path)
    fingerprint = request_fingerprint(request.method, template, body.model_dump(mode="json"))
    return IdempotencyScope(client_id=principal.user_id, operation=operation, key=key, fingerprint=fingerprint)


def get_payments(request: Request) -> PaymentApplicationService:
    return request.app.state.payments  # type: ignore[no-any-return]


def get_queries(request: Request) -> InternalQueries:
    return request.app.state.queries  # type: ignore[no-any-return]
