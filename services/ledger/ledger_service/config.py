"""Ledger service settings (environment based). / Defter servisi ayarları (ortam değişkenleri)."""

from __future__ import annotations

from functools import lru_cache

from finflow_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "ledger-service"
    database_url: str = "postgresql+psycopg://finflow:finflow@localhost:15432/finflow_ledger"
    port: int = 8805
    metrics_port: int = 9100
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: float = 30.0
    db_echo: bool = False
    #: Deliveries of a ledger command that may wait for a missing ``account.created`` before we give up.
    #: Eksik ``account.created`` için beklenecek teslimat sayısı; sonra UNKNOWN_ACCOUNT ile reddedilir.
    unknown_account_max_attempts: int = 3
    outbox_batch_size: int = 200
    outbox_poll_interval: float = 0.25
    #: The FX rate book is owned by the payment service. / Kur defterinin sahibi ödeme servisidir.
    payment_service_url: str = "http://localhost:8803"
    #: Periodic FX revaluation (seconds, 0 = only on demand). / Periyodik kur değerlemesi (0 = yalnızca istekle).
    fx_revaluation_interval_seconds: int = 900
    #: Extra ledger shards, "1=<db url>,2=<db url>"; shard 0 is DATABASE_URL (ADR-0015).
    #: Ek defter parçaları; parça 0 DATABASE_URL'dir.
    ledger_shards: str = ""
    #: Tenant → shard, "acme=1,globex=1"; unlisted tenants live in shard 0. / Kiracı → parça.
    tenant_shards: str = ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
