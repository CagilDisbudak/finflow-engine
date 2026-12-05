"""FastAPI integration: middleware, error handlers, auth dependencies, health, metrics, pagination.

FastAPI entegrasyonu: ara katmanlar, hata işleyicileri, yetkilendirme bağımlılıkları, sağlık ve metrikler.
"""

from __future__ import annotations

import hmac
import math
import time
from collections.abc import Callable, Sequence
from typing import Annotated, Any, Generic, TypeVar

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from finflow_common.auth.principal import Principal
from finflow_common.auth.tokens import TokenVerifier, bearer_token
from finflow_common.chaos import Chaos
from finflow_common.context import CORRELATION_HEADER, correlation_id_var, new_correlation_id, sanitize_correlation_id
from finflow_common.errors import ApiError, ErrorCode, PermissionDenied, error_body
from finflow_common.events.schemas import Role
from finflow_common.logging import get_logger
from finflow_common.metrics import HTTP_LATENCY, HTTP_REQUESTS, render_latest
from finflow_common.tracing import instrument_fastapi

log = get_logger(__name__)
T = TypeVar("T")

ReadinessCheck = Callable[[], None]


class CorrelationIdMiddleware:
    """Binds ``X-Correlation-ID`` for the request and echoes it in the response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = dict(scope.get("headers") or []).get(CORRELATION_HEADER.lower().encode())
        cid = sanitize_correlation_id(raw.decode() if raw else None) or new_correlation_id()
        token = correlation_id_var.set(cid)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((CORRELATION_HEADER.encode(), cid.encode()))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"x-frame-options", b"DENY"))
                headers.append((b"referrer-policy", b"no-referrer"))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            correlation_id_var.reset(token)


def install_common(
    app: FastAPI,
    service: str,
    *,
    readiness_checks: dict[str, ReadinessCheck] | None = None,
    chaos: Chaos | None = None,
) -> None:
    """Install middleware, exception handlers, ``/health/*`` and ``/metrics`` on an app."""
    checks = readiness_checks or {}
    _never_encode_decimal_as_float()

    @app.middleware("http")
    async def metrics_and_chaos(request: Request, call_next: Callable[[Request], Any]) -> Response:
        path = request.url.path
        is_probe = path.startswith("/health") or path == "/metrics"
        if chaos is not None and not is_probe and not path.startswith("/internal"):
            if chaos.active("unavailable"):
                return JSONResponse(
                    error_body("SERVICE_UNAVAILABLE", f"{service} is unavailable (simulated)"), status_code=503
                )
        started = time.perf_counter()
        response: Response = await call_next(request)
        if chaos is not None and not is_probe:
            # Simulated slow network: the work is already done, only the response is late.
            delay = chaos.value("delay_ms")
            if delay:
                import asyncio

                await asyncio.sleep(min(int(delay), 60_000) / 1000)
        route = request.scope.get("route")
        template = getattr(route, "path", "unmatched")
        if not is_probe:
            HTTP_REQUESTS.labels(service, request.method, template, response.status_code).inc()
            HTTP_LATENCY.labels(service, request.method, template).observe(time.perf_counter() - started)
        return response

    app.add_middleware(CorrelationIdMiddleware)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(exc.to_body(), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(p) for p in e.get("loc", []) if p != "body"),
                "message": e.get("msg"),
                "type": e.get("type"),
            }
            for e in exc.errors()
        ]
        return JSONResponse(
            error_body("VALIDATION_ERROR", "Request validation failed", {"errors": errors}), status_code=400
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            401: "AUTHENTICATION_REQUIRED",
            403: "PERMISSION_DENIED",
            404: "NOT_FOUND",
            405: "VALIDATION_ERROR",
            429: "RATE_LIMITED",
        }.get(exc.status_code, "INTERNAL_ERROR")
        return JSONResponse(error_body(code, str(exc.detail)), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", error=str(exc))
        return JSONResponse(error_body("INTERNAL_ERROR", "An unexpected error occurred"), status_code=500)

    @app.get("/health/live", include_in_schema=False)
    def live() -> dict[str, str]:
        return {"status": "ok", "service": service}

    @app.get("/health/ready", include_in_schema=False)
    def ready() -> JSONResponse:
        results: dict[str, str] = {}
        healthy = True
        for name, check in checks.items():
            try:
                check()
                results[name] = "ok"
            except Exception as exc:
                healthy = False
                results[name] = f"error: {exc.__class__.__name__}"
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "service": service, "checks": results},
            status_code=200 if healthy else 503,
        )

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        body, content_type = render_latest()
        return Response(body, media_type=content_type)

    instrument_fastapi(app)


def _never_encode_decimal_as_float() -> None:
    """FastAPI's ``jsonable_encoder`` turns ``Decimal`` into ``float`` for plain dict responses.

    Money must never become a float, so encode as a fixed-point string instead.
    FastAPI varsayılan olarak Decimal'i float'a çevirir; para asla float olmamalıdır.
    """
    from decimal import Decimal

    import fastapi.encoders

    fastapi.encoders.ENCODERS_BY_TYPE[Decimal] = lambda d: format(d, "f")


# ------------------------------------------------------------------------------------------ auth
def principal_dependency(verifier_factory: Callable[[], TokenVerifier]) -> Callable[..., Principal]:
    """Create a dependency returning the authenticated :class:`Principal`."""

    def _get_principal(authorization: Annotated[str | None, Header()] = None) -> Principal:
        return verifier_factory().verify(bearer_token(authorization))

    return _get_principal


def require_roles(get_principal: Callable[..., Principal], *roles: Role) -> Callable[..., Principal]:
    # Default-value style on purpose: with postponed annotations FastAPI cannot resolve a closure
    # variable inside ``Annotated[...]``. / Kapanış değişkeni Annotated içinde çözülemediği için.
    def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has_role(*roles):
            raise PermissionDenied()
        return principal

    return _dep


def internal_token_dependency(expected_token: Callable[[], str]) -> Callable[..., None]:
    """Protect ``/internal/v1/*`` endpoints with a shared service token (constant-time compare)."""

    def _dep(x_internal_token: Annotated[str | None, Header()] = None) -> None:
        if not x_internal_token or not hmac.compare_digest(x_internal_token, expected_token()):
            raise ApiError(ErrorCode.PERMISSION_DENIED, "Invalid internal token")

    return _dep


# ------------------------------------------------------------------------------------ pagination
class Page(BaseModel, Generic[T]):
    items: list[T]
    page: int
    page_size: int
    total: int
    total_pages: int

    @classmethod
    def build(cls, items: Sequence[T], page: int, page_size: int, total: int) -> Page[T]:
        return cls(
            items=list(items),
            page=page,
            page_size=page_size,
            total=total,
            total_pages=math.ceil(total / page_size) if page_size else 0,
        )


class PageParams(BaseModel):
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def page_params(
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PageParams:
    return PageParams(page=page, page_size=page_size)
