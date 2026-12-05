"""Streaming reverse proxy with per-upstream circuit breakers. / Arka uç başına devre kesicili akışlı ters vekil.

* Request and response bodies are streamed (no buffering); ``Content-Length`` is forwarded so that WSGI
  upstreams (Django) receive non-chunked bodies. / Gövdeler akış halinde iletilir; WSGI servisler için
  ``Content-Length`` korunur.
* Only an allow-list of request headers is forwarded (never ``Cookie`` or ``X-Internal-Token``).
  / Yalnızca izinli başlıklar iletilir.
* Upstream 5xx responses, connection errors and timeouts count as circuit-breaker failures; an open
  circuit fails fast with ``503 CIRCUIT_OPEN``. / 5xx yanıtlar, bağlantı hataları ve zaman aşımları devre
  kesici hatası sayılır; açık devre hızlıca ``503 CIRCUIT_OPEN`` döner.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import httpx
from fastapi import FastAPI, Request
from finflow_common.context import get_correlation_id
from finflow_common.errors import ApiError, ErrorCode, NotFound
from finflow_common.logging import get_logger
from finflow_common.resilience import CircuitBreaker, CircuitOpenError, CircuitState
from opentelemetry import propagate
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

from gateway_service import routing
from gateway_service.config import GatewaySettings
from gateway_service.metrics import UPSTREAM_LATENCY, UPSTREAM_REQUESTS
from gateway_service.upstreams import UpstreamRegistry

log = get_logger(__name__)

PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

FORWARD_REQUEST_HEADERS: tuple[str, ...] = (
    "authorization",
    "idempotency-key",
    "content-type",
    "content-length",
    "accept",
    "accept-language",
    "accept-encoding",
    "user-agent",
    "if-none-match",
    "if-match",
    "traceparent",
    "tracestate",
)
HOP_BY_HOP: frozenset[bytes] = frozenset(
    {
        b"connection",
        b"keep-alive",
        b"proxy-authenticate",
        b"proxy-authorization",
        b"te",
        b"trailer",
        b"trailers",
        b"transfer-encoding",
        b"upgrade",
    }
)
# Added again by the gateway's own middleware (or the ASGI server) → drop to avoid duplicates.
# Gateway ara katmanı (veya ASGI sunucusu) tarafından yeniden eklenenler → çift başlığı önlemek için atılır.
DROP_RESPONSE_HEADERS: frozenset[bytes] = HOP_BY_HOP | {
    b"server",
    b"date",
    b"x-correlation-id",
    b"x-content-type-options",
    b"x-frame-options",
    b"referrer-policy",
}


class BodyTooLarge(Exception):
    """Raised while streaming a request body that exceeds the limit. / Gövde sınırı aşıldığında fırlatılır."""


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class ReverseProxy:
    def __init__(self, client: httpx.AsyncClient, registry: UpstreamRegistry, settings: GatewaySettings) -> None:
        self.client = client
        self.registry = registry
        self.settings = settings

    # ------------------------------------------------------------------ headers
    def build_headers(self, request: Request) -> dict[str, str]:
        headers: dict[str, str] = {}
        for name in FORWARD_REQUEST_HEADERS:
            value = request.headers.get(name)
            if value is not None:
                headers[name] = value
        # Never let httpx ask for a compression the original client did not accept.
        headers.setdefault("accept-encoding", "identity")
        headers["x-correlation-id"] = get_correlation_id()
        ip = client_ip(request)
        prior = request.headers.get("x-forwarded-for")
        headers["x-forwarded-for"] = f"{prior}, {ip}" if prior else ip
        headers["x-forwarded-proto"] = request.url.scheme
        if request.headers.get("host"):
            headers["x-forwarded-host"] = request.headers["host"]
        propagate.inject(headers)  # W3C trace context of the gateway span (if any)
        return headers

    @staticmethod
    def filter_response_headers(raw: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
        result = []
        for key, value in raw:
            k = key.lower()
            # Upstream CORS headers would duplicate the gateway's CORS headers (browsers reject duplicates).
            if k in DROP_RESPONSE_HEADERS or k.startswith(b"access-control-"):
                continue
            result.append((k, value))
        return result

    async def _request_body(self, request: Request) -> AsyncIterator[bytes]:
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > self.settings.proxy_max_body_bytes:
                raise BodyTooLarge()
            if chunk:
                yield chunk

    # ------------------------------------------------------------------ forwarding
    def upstream_url(self, base_url: str, request: Request) -> str:
        raw_path = request.scope.get("raw_path")
        path = raw_path.decode("latin-1") if raw_path else request.url.path
        query = request.scope.get("query_string", b"").decode("latin-1")
        return f"{base_url}{path}" + (f"?{query}" if query else "")

    async def forward(self, request: Request, upstream_name: str) -> Response:
        upstream = self.registry.get(upstream_name)
        if upstream is None:
            raise NotFound("Route")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > self.settings.proxy_max_body_bytes:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                "Request body too large",
                status=413,
                details={"max_bytes": self.settings.proxy_max_body_bytes},
            )

        breaker = upstream.breaker
        was_half_open = breaker.state is CircuitState.HALF_OPEN
        try:
            breaker.before_call()
        except CircuitOpenError as exc:
            UPSTREAM_REQUESTS.labels(upstream_name, request.method, "circuit_open").inc()
            raise ApiError(
                ErrorCode.CIRCUIT_OPEN,
                f"{upstream_name} service circuit is open, retry later",
                details={"upstream": upstream_name, "retry_after_seconds": self.settings.circuit_recovery_seconds},
            ) from exc

        has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
        upstream_request = self.client.build_request(
            request.method,
            self.upstream_url(upstream.base_url, request),
            headers=self.build_headers(request),
            content=self._request_body(request) if has_body else None,
        )
        started = time.perf_counter()
        try:
            upstream_response = await self.client.send(upstream_request, stream=True)
        except BodyTooLarge as exc:
            self._release_neutral(breaker, was_half_open)
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                "Request body too large",
                status=413,
                details={"max_bytes": self.settings.proxy_max_body_bytes},
            ) from exc
        except httpx.PoolTimeout as exc:
            # Local resource exhaustion, not an upstream fault. / Yerel kaynak tükenmesi, arka uç hatası değil.
            self._release_neutral(breaker, was_half_open)
            raise self._transport_error(upstream_name, request, exc, 503, "gateway connection pool exhausted") from exc
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            breaker.record_failure()
            raise self._transport_error(upstream_name, request, exc, 503, "unreachable") from exc
        except httpx.TimeoutException as exc:
            breaker.record_failure()
            raise self._transport_error(upstream_name, request, exc, 504, "timed out") from exc
        except httpx.TransportError as exc:
            breaker.record_failure()
            raise self._transport_error(upstream_name, request, exc, 503, "connection error") from exc
        except asyncio.CancelledError:
            # Client went away; never leave a half-open trial dangling. / İstemci ayrıldı.
            self._release_neutral(breaker, was_half_open)
            raise

        status = upstream_response.status_code
        if status >= 500:
            breaker.record_failure()
        else:
            breaker.record_success()
        UPSTREAM_LATENCY.labels(upstream_name).observe(time.perf_counter() - started)
        UPSTREAM_REQUESTS.labels(upstream_name, request.method, str(status)).inc()

        raw_headers = self.filter_response_headers(upstream_response.headers.raw)
        buffered = upstream_response.is_stream_consumed  # in-memory transports pre-read (and decode) the body
        if buffered:
            content = upstream_response.content
            raw_headers = [(k, v) for k, v in raw_headers if k not in (b"content-encoding", b"content-length")]
            raw_headers.append((b"content-length", str(len(content)).encode()))

        async def body() -> AsyncIterator[bytes]:
            try:
                if buffered:
                    yield upstream_response.content
                    return
                # Raw bytes: compressed bodies pass through untouched (content-encoding is kept).
                # Ham baytlar: sıkıştırılmış gövdeler olduğu gibi iletilir.
                async for chunk in upstream_response.aiter_raw():
                    yield chunk
            finally:
                await upstream_response.aclose()

        response = StreamingResponse(body(), status_code=status, background=BackgroundTask(upstream_response.aclose))
        response.raw_headers = raw_headers
        return response

    @staticmethod
    def _release_neutral(breaker: CircuitBreaker, was_half_open: bool) -> None:
        if was_half_open:
            breaker.record_failure()

    def _transport_error(self, upstream: str, request: Request, exc: Exception, status: int, what: str) -> ApiError:
        UPSTREAM_REQUESTS.labels(upstream, request.method, f"error_{status}").inc()
        log.warning(
            "upstream_error", upstream=upstream, path=request.url.path, error=exc.__class__.__name__, status=status
        )
        return ApiError(
            ErrorCode.SERVICE_UNAVAILABLE,
            f"{upstream} service {what}",
            status=status,
            details={"upstream": upstream, "reason": exc.__class__.__name__},
        )


def install_proxy_routes(app: FastAPI) -> None:
    """Catch-all routes; register them after the gateway-owned routes. / Gateway rotalarından sonra eklenir."""

    @app.api_route(routing.JWKS_PATH, methods=["GET", "HEAD"], include_in_schema=False)
    async def jwks(request: Request) -> Response:
        return await request.app.state.runtime.proxy.forward(request, "identity")

    @app.api_route("/api/v1/{path:path}", methods=PROXY_METHODS, include_in_schema=False)
    async def proxy(request: Request, path: str) -> Response:  # noqa: ARG001 - path consumed by the router
        target = routing.resolve(request.url.path)
        if target is None or target == routing.GATEWAY:
            raise NotFound("Route")
        return await request.app.state.runtime.proxy.forward(request, target)
