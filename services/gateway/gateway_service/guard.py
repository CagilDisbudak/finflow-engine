"""Edge guard middleware: path safety, JWT pre-verification, rate limiting.

Uç koruma ara katmanı: yol güvenliği, JWT ön doğrulaması, hız sınırlama.

Runs inside the correlation-id middleware (so error bodies carry the correlation id) and before routing,
so gateway-owned and proxied routes are protected identically. The verified principal is stored in
``request.state.principal`` for gateway-owned endpoints.
Korelasyon kimliği ara katmanının içinde ve yönlendirmeden önce çalışır; doğrulanmış kullanıcı
``request.state.principal`` içinde saklanır.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from finflow_common.errors import ApiError, ErrorCode, error_body
from finflow_common.logging import get_logger
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from gateway_service import routing
from gateway_service.metrics import AUTH_FAILURES, RATE_LIMITED

if TYPE_CHECKING:
    from gateway_service.runtime import GatewayRuntime

log = get_logger(__name__)


class GatewayGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        # 1) Internal endpoints are never routed; dot segments could be normalised into them.
        #    İç uç noktalar asla yönlendirilmez; nokta segmentleri bunlara normalleşebilir.
        if routing.is_internal(path) or routing.has_dot_segments(path):
            await self._reject(scope, receive, send, ApiError(ErrorCode.NOT_FOUND, "Route not found"))
            return
        if not routing.is_api(path):
            await self.app(scope, receive, send)
            return

        runtime: GatewayRuntime = scope["app"].state.runtime
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers") or []}
        state = scope.setdefault("state", {})
        state["principal"] = None

        # 2) JWT pre-verification on non-public routes. / Herkese açık olmayan rotalarda JWT ön doğrulaması.
        if not routing.is_public(path):
            try:
                state["principal"] = await runtime.authenticator.authenticate(headers.get("authorization"))
            except ApiError as exc:
                AUTH_FAILURES.labels(str(exc.code)).inc()
                await self._reject(scope, receive, send, exc)
                return

        # 3) Sliding-window rate limit. / Kayan pencere hız sınırı.
        extra_headers: list[tuple[bytes, bytes]] = []
        if runtime.settings.rate_limit_enabled:
            principal = state["principal"]
            ip = self._client_ip(scope, headers, runtime.settings.rate_limit_trust_forwarded_for)
            policy, identity = runtime.rate_limiter.select(
                scope["method"], path, str(principal.user_id) if principal else None, ip
            )
            result = await runtime.rate_limiter.hit(policy, identity)
            rl_headers = [(k.encode(), v.encode()) for k, v in result.headers()]
            if not result.allowed:
                RATE_LIMITED.labels(policy.name).inc()
                log.info("rate_limited", policy=policy.name, identity=identity, path=path)
                exc = ApiError(
                    ErrorCode.RATE_LIMITED,
                    "Too many requests, slow down",
                    details={
                        "policy": policy.name,
                        "limit": result.limit,
                        "window_seconds": policy.window_seconds,
                        "retry_after_seconds": result.reset_seconds,
                    },
                )
                await self._reject(
                    scope, receive, send, exc, [*rl_headers, (b"retry-after", str(result.reset_seconds).encode())]
                )
                return
            extra_headers = rl_headers

        if not extra_headers:
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *extra_headers]
            await send(message)

        await self.app(scope, receive, send_with_headers)

    @staticmethod
    def _client_ip(scope: Scope, headers: dict[str, str], trust_forwarded: bool) -> str:
        if trust_forwarded and headers.get("x-forwarded-for"):
            return headers["x-forwarded-for"].split(",")[0].strip()
        client = scope.get("client")
        return client[0] if client else "unknown"

    @staticmethod
    async def _reject(
        scope: Scope, receive: Receive, send: Send, exc: ApiError, headers: list[tuple[bytes, bytes]] | None = None
    ) -> None:
        response = JSONResponse(error_body(str(exc.code), exc.message, exc.details), status_code=exc.status)
        if headers:
            response.raw_headers.extend(headers)
        await response(scope, receive, send)
