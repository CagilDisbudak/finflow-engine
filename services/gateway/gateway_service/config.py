"""Gateway settings read from environment variables. / Ortam değişkenlerinden okunan gateway ayarları.

Every value has a safe local-development default; Docker Compose / Kubernetes override them.
Her değerin güvenli bir yerel geliştirme varsayılanı vardır; Docker Compose / Kubernetes bunları ezer.
"""

from __future__ import annotations

from functools import lru_cache

from finflow_common.settings import ServiceSettings

from gateway_service import __version__

UPSTREAM_NAMES: tuple[str, ...] = (
    "identity",
    "account",
    "payment",
    "orchestrator",
    "ledger",
    "fraud",
    "notification",
    "reporting",
)


class GatewaySettings(ServiceSettings):
    service_name: str = "gateway"
    app_version: str = __version__
    port: int = 8800

    # Upstream services (``<NAME>_SERVICE_URL``) / Arka uç servis adresleri
    identity_service_url: str = "http://localhost:8801"
    account_service_url: str = "http://localhost:8802"
    payment_service_url: str = "http://localhost:8803"
    orchestrator_service_url: str = "http://localhost:8804"
    ledger_service_url: str = "http://localhost:8805"
    fraud_service_url: str = "http://localhost:8806"
    notification_service_url: str = "http://localhost:8807"
    reporting_service_url: str = "http://localhost:8808"

    # CORS: comma separated origins / virgülle ayrılmış kökenler
    cors_origins: str = "http://localhost:5173"

    # Reverse proxy / Ters vekil
    proxy_connect_timeout: float = 3.0
    proxy_read_timeout: float = 30.0
    proxy_write_timeout: float = 30.0
    proxy_pool_timeout: float = 5.0
    proxy_max_connections: int = 200
    proxy_max_keepalive: int = 50
    proxy_max_body_bytes: int = 1_048_576

    # Circuit breaker (per upstream) / Devre kesici (her arka uç için)
    circuit_failure_threshold: int = 5
    circuit_recovery_seconds: float = 15.0

    # Rate limiting (sliding window, Redis) / Hız sınırlama (kayan pencere, Redis)
    rate_limit_enabled: bool = True
    rate_limit_default_per_min: int = 600
    rate_limit_auth_per_min: int = 30
    rate_limit_payment_write_per_min: int = 120
    rate_limit_window_seconds: float = 60.0
    rate_limit_trust_forwarded_for: bool = False
    rate_limit_redis_timeout: float = 0.3

    # Redis key namespace (rate limits + simulation runs) / Redis anahtar ad alanı
    redis_key_prefix: str = "gateway"
    # Redis used for chaos flags; must be the DB every service's ``Chaos`` reads (defaults to REDIS_URL).
    chaos_redis_url: str | None = None

    # Aggregation endpoints / Birleştirme uç noktaları
    health_timeout_seconds: float = 2.0
    outbox_timeout_seconds: float = 3.0
    openapi_timeout_seconds: float = 3.0
    openapi_cache_seconds: float = 30.0

    # Failure simulation / Hata simülasyonu
    gateway_self_url: str = "http://localhost:8800"
    simulation_run_ttl_seconds: int = 86_400
    simulation_time_scale: float = 1.0
    simulation_poll_interval_seconds: float = 0.5
    simulation_payment_timeout_seconds: float = 120.0
    simulation_health_timeout_seconds: float = 120.0
    simulation_run_timeout_seconds: float = 600.0
    simulation_fault_ttl_seconds: int = 300
    # Services cache chaos flags ~1 s / servisler hata bayraklarını ~1 sn önbellekler
    simulation_fault_propagation_seconds: float = 1.5
    simulation_email_domain: str = "finflow.local"
    simulation_max_runs_listed: int = 50

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def upstream_urls(self) -> dict[str, str]:
        return {name: str(getattr(self, f"{name}_service_url")).rstrip("/") for name in UPSTREAM_NAMES}

    @property
    def effective_chaos_redis_url(self) -> str:
        return self.chaos_redis_url or self.redis_url


@lru_cache(maxsize=1)
def get_settings() -> GatewaySettings:
    return GatewaySettings()
