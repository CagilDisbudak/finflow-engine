"""Upstream registry with one circuit breaker per service. / Her servis için bir devre kesicili arka uç kaydı."""

from __future__ import annotations

from dataclasses import dataclass

from finflow_common.resilience import CircuitBreaker

from gateway_service.config import GatewaySettings


@dataclass
class Upstream:
    name: str
    base_url: str
    breaker: CircuitBreaker


class UpstreamRegistry:
    def __init__(self, settings: GatewaySettings) -> None:
        self.upstreams: dict[str, Upstream] = {
            name: Upstream(
                name=name,
                base_url=url,
                breaker=CircuitBreaker(
                    name,
                    service="gateway",
                    failure_threshold=settings.circuit_failure_threshold,
                    recovery_timeout=settings.circuit_recovery_seconds,
                ),
            )
            for name, url in settings.upstream_urls.items()
        }

    def get(self, name: str) -> Upstream | None:
        return self.upstreams.get(name)

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.upstreams.values())

    def names(self) -> list[str]:
        return list(self.upstreams)
