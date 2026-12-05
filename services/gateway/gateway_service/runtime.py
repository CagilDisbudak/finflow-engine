"""Process-wide gateway components created in the lifespan. / Lifespan içinde oluşturulan gateway bileşenleri."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import redis
import redis.asyncio as aioredis
from fastapi import FastAPI

from gateway_service.config import GatewaySettings
from gateway_service.openapi_merge import OpenApiAggregator, build_gateway_spec
from gateway_service.proxy import ReverseProxy
from gateway_service.ratelimit import RateLimiter
from gateway_service.security import Authenticator
from gateway_service.simulations.client import SimulationClient
from gateway_service.simulations.faults import FaultService
from gateway_service.simulations.runner import SimulationRunner, timing_from_settings
from gateway_service.simulations.store import RunStore
from gateway_service.upstreams import UpstreamRegistry

TransportFactory = Callable[[FastAPI], httpx.AsyncBaseTransport]


@dataclass
class GatewayRuntime:
    settings: GatewaySettings
    http: httpx.AsyncClient
    redis: Any
    chaos_redis: Any
    registry: UpstreamRegistry
    proxy: ReverseProxy
    authenticator: Authenticator
    rate_limiter: RateLimiter
    faults: FaultService
    runs: RunStore
    runner: SimulationRunner
    openapi: OpenApiAggregator

    async def aclose(self) -> None:
        await self.runner.shutdown()
        await self.http.aclose()
        await self.redis.aclose()
        self.chaos_redis.close()


def build_runtime(
    app: FastAPI,
    settings: GatewaySettings,
    *,
    upstream_transport: httpx.AsyncBaseTransport | None = None,
    self_transport_factory: TransportFactory | None = None,
) -> GatewayRuntime:
    timeout = httpx.Timeout(
        connect=settings.proxy_connect_timeout,
        read=settings.proxy_read_timeout,
        write=settings.proxy_write_timeout,
        pool=settings.proxy_pool_timeout,
    )
    limits = httpx.Limits(
        max_connections=settings.proxy_max_connections,
        max_keepalive_connections=settings.proxy_max_keepalive,
        keepalive_expiry=30,
    )
    # One pooled client for every upstream (keep-alive connections are reused).
    # Tüm arka uçlar için tek havuzlu istemci (kalıcı bağlantılar yeniden kullanılır).
    http = httpx.AsyncClient(
        transport=upstream_transport or httpx.AsyncHTTPTransport(limits=limits, retries=0),
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    )
    redis_timeout = settings.rate_limit_redis_timeout
    async_redis = aioredis.Redis.from_url(
        settings.redis_url, decode_responses=True, socket_timeout=redis_timeout, socket_connect_timeout=redis_timeout
    )
    chaos_redis = redis.Redis.from_url(
        settings.effective_chaos_redis_url, decode_responses=True, socket_timeout=1.0, socket_connect_timeout=1.0
    )
    registry = UpstreamRegistry(settings)
    faults = FaultService(chaos_redis)
    runs = RunStore(
        async_redis, settings.redis_key_prefix, settings.simulation_run_ttl_seconds, settings.simulation_max_runs_listed
    )

    def client_factory(run_id: str) -> SimulationClient:
        transport = self_transport_factory(app) if self_transport_factory else None
        return SimulationClient(settings.gateway_self_url, correlation_id=run_id, transport=transport)

    return GatewayRuntime(
        settings=settings,
        http=http,
        redis=async_redis,
        chaos_redis=chaos_redis,
        registry=registry,
        proxy=ReverseProxy(http, registry, settings),
        authenticator=Authenticator.from_settings(settings),
        rate_limiter=RateLimiter(async_redis, settings),
        faults=faults,
        runs=runs,
        runner=SimulationRunner(settings, runs, faults, client_factory, timing_from_settings(settings)),
        openapi=OpenApiAggregator(http, registry, settings, build_gateway_spec(app, settings.app_version)),
    )
