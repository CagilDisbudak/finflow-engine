"""FinFlow API Gateway application (``uvicorn gateway_service.main:app``). / FinFlow API Gateway uygulaması.

Middleware order (outermost first) / Ara katman sırası (dıştan içe):
CORS → correlation id → metrics (install_common) → guard (internal block, JWT, rate limit) → router.
Gateway-owned routes are registered before the catch-all proxy route.
Gateway'e ait rotalar genel vekil rotasından önce kaydedilir.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from finflow_common.fastapi_support import install_common
from finflow_common.logging import configure_logging, get_logger
from finflow_common.tracing import configure_tracing
from starlette.middleware.cors import CORSMiddleware

from gateway_service import openapi_merge, system
from gateway_service.config import GatewaySettings, get_settings
from gateway_service.guard import GatewayGuardMiddleware
from gateway_service.proxy import install_proxy_routes
from gateway_service.runtime import TransportFactory, build_runtime
from gateway_service.simulations import api as simulations_api

log = get_logger(__name__)

CORS_ALLOW_HEADERS = [
    "Authorization",
    "Content-Type",
    "Idempotency-Key",
    "X-Correlation-ID",
    "Accept",
    "Accept-Language",
    "X-Requested-With",
]
CORS_EXPOSE_HEADERS = [
    "X-Correlation-ID",
    "Idempotent-Replayed",
    "Retry-After",
    "X-RateLimit-Limit",
    "X-RateLimit-Remaining",
    "X-RateLimit-Reset",
    "Content-Disposition",
]


def create_app(
    settings: GatewaySettings | None = None,
    *,
    upstream_transport: httpx.AsyncBaseTransport | None = None,
    self_transport_factory: TransportFactory | None = None,
) -> FastAPI:
    """Build the gateway; transports are injectable for tests. / Testler için taşıyıcılar enjekte edilebilir."""
    settings = settings or get_settings()
    configure_logging(settings.service_name)
    configure_tracing(settings.service_name)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = build_runtime(
            app, settings, upstream_transport=upstream_transport, self_transport_factory=self_transport_factory
        )
        app.state.runtime = runtime
        log.info(
            "gateway_started",
            upstreams=settings.upstream_urls,
            chaos_enabled=settings.chaos_enabled,
            rate_limit_enabled=settings.rate_limit_enabled,
        )
        try:
            yield
        finally:
            # Graceful shutdown: stop simulations (clears faults), then close pools.
            # Düzgün kapanış: simülasyonları durdur (hataları temizler), sonra havuzları kapat.
            await runtime.aclose()
            log.info("gateway_stopped")

    app = FastAPI(
        title="FinFlow API Gateway",
        version=settings.app_version,
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )

    def http_client_ready() -> None:
        runtime = getattr(app.state, "runtime", None)
        if runtime is None or runtime.http.is_closed:
            raise RuntimeError("gateway not started")

    # Added first → innermost (runs after correlation-id / metrics middleware).
    # İlk eklenen en içte çalışır (korelasyon kimliği ve metrik ara katmanlarından sonra).
    app.add_middleware(GatewayGuardMiddleware)
    install_common(app, settings.service_name, readiness_checks={"http_client": http_client_ready})
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=CORS_ALLOW_HEADERS,
        expose_headers=CORS_EXPOSE_HEADERS,
        max_age=600,
    )

    app.include_router(system.router)
    app.include_router(simulations_api.router)
    app.include_router(openapi_merge.router)
    install_proxy_routes(app)
    return app


app = create_app()
