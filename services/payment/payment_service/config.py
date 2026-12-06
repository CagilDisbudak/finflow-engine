"""Payment Service settings (environment variables only, no hard-coded secrets).

Ödeme servisi ayarları (yalnızca ortam değişkenleri; gizli bilgiler koda gömülmez).
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache

from pydantic import Field

from finflow_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "payment-service"
    port: int = 8803
    database_url: str = "postgresql+psycopg://finflow:finflow@localhost:15432/finflow_payment"
    #: Redis DB 3 = payment (port − 8800). / Redis DB 3 ödeme servisine aittir.
    redis_url: str = "redis://localhost:16379/3"
    celery_broker_url: str | None = None
    metrics_port: int = 9100

    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)

    # Account Service internal API (fallback when the account_directory projection lags behind).
    # Hesap servisi iç API'si (account_directory projeksiyonu geride kaldığında yedek kaynak).
    account_service_url: str = "http://localhost:8802"
    account_service_timeout_seconds: float = Field(default=3.0, gt=0)
    account_service_attempts: int = Field(default=3, ge=1)

    # Idempotency (FR-IDEM). / Idempotency ayarları.
    idempotency_ttl_hours: int = Field(default=24, ge=1, le=24 * 30)
    idempotency_cache_enabled: bool = True
    idempotency_cache_ttl_seconds: int = Field(default=3600, ge=1)
    idempotency_purge_batch_size: int = Field(default=5000, ge=1)
    idempotency_purge_interval_seconds: float = Field(default=3600.0, gt=0)

    # Business rules. / İş kuralları.
    customer_deposit_limit: Decimal = Decimal("50000.00")
    #: Client spread on cross-currency transfers (basis points) and quote lifetime.
    #: Dövizli transferlerde müşteri marjı (baz puan) ve teklif geçerlilik süresi.
    fx_spread_bps: int = Field(default=50, ge=0, le=1000)
    fx_quote_ttl_seconds: int = Field(default=60, ge=5, le=3600)
    scheduled_max_horizon_days: int = Field(default=365, ge=1)
    scheduled_dispatch_interval_seconds: float = Field(default=15.0, gt=0)
    scheduled_dispatch_batch_size: int = Field(default=100, ge=1)

    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
