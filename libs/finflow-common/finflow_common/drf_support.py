"""Django / DRF integration: JWT authentication, role permissions, errors, pagination, middleware.

Django / DRF entegrasyonu: JWT kimlik doğrulama, rol izinleri, hata biçimi, sayfalama, ara katmanlar.

Settings used / Kullanılan ayarlar: ``FINFLOW_JWKS_URL``, ``FINFLOW_JWT_PUBLIC_KEY``, ``FINFLOW_JWT_ISSUER``,
``FINFLOW_JWT_AUDIENCE``, ``FINFLOW_INTERNAL_API_TOKEN``, ``FINFLOW_SERVICE_NAME``.
"""

from __future__ import annotations

import hmac
import math
import time
import uuid
from functools import lru_cache
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from rest_framework import exceptions as drf_exc
from rest_framework.authentication import BaseAuthentication
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from finflow_common.auth.principal import Principal
from finflow_common.auth.tokens import TokenVerifier, bearer_token
from finflow_common.context import CORRELATION_HEADER, correlation_id_var, new_correlation_id, sanitize_correlation_id
from finflow_common.errors import ApiError, error_body
from finflow_common.events.schemas import Role
from finflow_common.logging import get_logger
from finflow_common.metrics import HTTP_LATENCY, HTTP_REQUESTS, render_latest

log = get_logger(__name__)


class PrincipalUser:
    """Lightweight user object for DRF built from JWT claims (no DB lookup)."""

    is_authenticated = True
    is_anonymous = False

    def __init__(self, principal: Principal) -> None:
        self.principal = principal
        self.id = principal.user_id
        self.pk = principal.user_id
        self.role = principal.role

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.role}:{self.id}"


@lru_cache(maxsize=1)
def get_verifier() -> TokenVerifier:
    return TokenVerifier(
        jwks_url=None if getattr(settings, "FINFLOW_JWT_PUBLIC_KEY", None) else settings.FINFLOW_JWKS_URL,
        public_key=getattr(settings, "FINFLOW_JWT_PUBLIC_KEY", None),
        issuer=getattr(settings, "FINFLOW_JWT_ISSUER", "finflow-identity"),
        audience=getattr(settings, "FINFLOW_JWT_AUDIENCE", "finflow-api"),
    )


class JWTPrincipalAuthentication(BaseAuthentication):
    """Verifies RS256 bearer tokens issued by the identity service."""

    def authenticate(self, request: Any) -> tuple[PrincipalUser, str] | None:
        header = request.META.get("HTTP_AUTHORIZATION")
        if not header:
            return None
        token = bearer_token(header)
        principal = get_verifier().verify(token)
        return PrincipalUser(principal), token

    def authenticate_header(self, request: Any) -> str:
        return 'Bearer realm="finflow"'


def principal_of(request: Any) -> Principal:
    user = getattr(request, "user", None)
    if not isinstance(user, PrincipalUser):
        raise drf_exc.NotAuthenticated()
    return user.principal


def HasRole(*roles: Role) -> type[BasePermission]:
    """Permission class factory: ``permission_classes = [HasRole(Role.ADMIN, Role.OPERATOR)]``."""

    class _HasRole(BasePermission):
        message = "You do not have permission to perform this action"

        def has_permission(self, request: Any, view: Any) -> bool:
            user = getattr(request, "user", None)
            return isinstance(user, PrincipalUser) and user.role in roles

    _HasRole.__name__ = f"HasRole_{'_'.join(r.value for r in roles)}"
    return _HasRole


class IsAuthenticatedPrincipal(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        return isinstance(getattr(request, "user", None), PrincipalUser)


class InternalTokenPermission(BasePermission):
    """For ``/internal/v1/*`` views: requires ``X-Internal-Token``."""

    def has_permission(self, request: Any, view: Any) -> bool:
        supplied = request.META.get("HTTP_X_INTERNAL_TOKEN", "")
        return bool(supplied) and hmac.compare_digest(supplied, settings.FINFLOW_INTERNAL_API_TOKEN)


_DRF_CODES = {
    drf_exc.NotAuthenticated: "AUTHENTICATION_REQUIRED",
    drf_exc.AuthenticationFailed: "TOKEN_INVALID",
    drf_exc.PermissionDenied: "PERMISSION_DENIED",
    drf_exc.NotFound: "NOT_FOUND",
    drf_exc.ValidationError: "VALIDATION_ERROR",
    drf_exc.ParseError: "VALIDATION_ERROR",
    drf_exc.MethodNotAllowed: "VALIDATION_ERROR",
    drf_exc.Throttled: "RATE_LIMITED",
}


def finflow_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """DRF ``EXCEPTION_HANDLER`` producing the standard error body."""
    # Imported lazily: rest_framework.views imports the authentication classes from this module.
    # Döngüsel içe aktarmayı önlemek için geç içe aktarılır.
    from rest_framework.views import exception_handler as drf_default_handler

    if isinstance(exc, ApiError):
        return Response(exc.to_body(), status=exc.status)
    from django.http import Http404

    if isinstance(exc, Http404):
        exc = drf_exc.NotFound()
    response = drf_default_handler(exc, context)
    if response is None:
        log.exception("unhandled_error", error=str(exc))
        return Response(error_body("INTERNAL_ERROR", "An unexpected error occurred"), status=500)
    code = next((c for cls, c in _DRF_CODES.items() if isinstance(exc, cls)), "VALIDATION_ERROR")
    if isinstance(exc, drf_exc.ValidationError):
        return Response(error_body(code, "Request validation failed", {"errors": response.data}), status=400)
    detail = response.data.get("detail", str(exc)) if isinstance(response.data, dict) else str(exc)
    return Response(error_body(code, str(detail)), status=response.status_code)


class StandardPagination(PageNumberPagination):
    """``{"items", "page", "page_size", "total", "total_pages"}`` like the FastAPI services."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_paginated_response(self, data: Any) -> Response:
        total = self.page.paginator.count
        size = self.get_page_size(self.request) or self.page_size
        return Response(
            {
                "items": data,
                "page": self.page.number,
                "page_size": size,
                "total": total,
                "total_pages": math.ceil(total / size) if size else 0,
            }
        )

    def get_paginated_response_schema(self, schema: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "items": schema,
                "page": {"type": "integer"},
                "page_size": {"type": "integer"},
                "total": {"type": "integer"},
                "total_pages": {"type": "integer"},
            },
        }


class CorrelationIdMiddleware:
    """Django middleware binding ``X-Correlation-ID`` + recording HTTP metrics."""

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response
        self.service = getattr(settings, "FINFLOW_SERVICE_NAME", "django-service")

    def __call__(self, request: HttpRequest) -> HttpResponse:
        cid = sanitize_correlation_id(request.headers.get(CORRELATION_HEADER)) or new_correlation_id()
        token = correlation_id_var.set(cid)
        started = time.perf_counter()
        try:
            response = self.get_response(request)
        finally:
            correlation_id_var.reset(token)
        response[CORRELATION_HEADER] = cid
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Frame-Options"] = "DENY"
        path = request.path
        if not (path.startswith("/health") or path == "/metrics"):
            match = getattr(request, "resolver_match", None)
            route = getattr(match, "route", None) or "unmatched"
            HTTP_REQUESTS.labels(self.service, request.method, route, response.status_code).inc()
            HTTP_LATENCY.labels(self.service, request.method, route).observe(time.perf_counter() - started)
        return response


class ChaosMiddleware:
    """Django counterpart of the FastAPI chaos hooks (``unavailable`` → 503, ``delay_ms``).

    Django için hata enjeksiyonu ara katmanı. Probes and ``/internal`` are never affected.
    Requires settings ``FINFLOW_CHAOS_SERVICE`` (e.g. ``"account"``); inactive unless ``CHAOS_ENABLED``.
    """

    def __init__(self, get_response: Any) -> None:
        from finflow_common.chaos import Chaos

        self.get_response = get_response
        self.chaos = Chaos(getattr(settings, "FINFLOW_CHAOS_SERVICE", "django"))

    def __call__(self, request: HttpRequest) -> HttpResponse:
        path = request.path
        exempt = path.startswith("/health") or path == "/metrics" or path.startswith("/internal")
        if not exempt and self.chaos.active("unavailable"):
            return JsonResponse(error_body("SERVICE_UNAVAILABLE", "Service unavailable (simulated)"), status=503)
        response = self.get_response(request)
        if not exempt:
            self.chaos.delay("delay_ms")
        return response


def metrics_view(_: HttpRequest) -> HttpResponse:
    body, content_type = render_latest()
    return HttpResponse(body, content_type=content_type)


def live_view(_: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok", "service": getattr(settings, "FINFLOW_SERVICE_NAME", "django")})


def make_ready_view(checks: dict[str, Any]) -> Any:
    def ready_view(_: HttpRequest) -> JsonResponse:
        results: dict[str, str] = {}
        healthy = True
        for name, check in checks.items():
            try:
                check()
                results[name] = "ok"
            except Exception as exc:
                healthy = False
                results[name] = f"error: {exc.__class__.__name__}"
        return JsonResponse(
            {"status": "ok" if healthy else "degraded", "checks": results}, status=200 if healthy else 503
        )

    return ready_view


def db_check() -> None:
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise drf_exc.NotFound() from exc
