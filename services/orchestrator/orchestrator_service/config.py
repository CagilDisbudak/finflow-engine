"""Orchestrator settings (environment based). / Orkestratör ayarları (ortam değişkenlerinden).

Saga timing / Saga zamanlaması:
* ``SAGA_STEP_TIMEOUT_SECONDS`` (15) – base wait for a reply before the command is re-sent.
  Bir yanıt beklenirken komut yeniden gönderilmeden önceki temel bekleme süresi.
* ``SAGA_MAX_ATTEMPTS`` (8) – re-sends before the saga becomes ``STUCK``.
  Saga ``STUCK`` durumuna geçmeden önceki yeniden gönderim sayısı.
* ``SAGA_RETRY_CAP_SECONDS`` (120) – upper bound of the exponential backoff. / Üstel bekleme üst sınırı.
"""

from __future__ import annotations

from functools import lru_cache

from finflow_common.settings import ServiceSettings


class OrchestratorSettings(ServiceSettings):
    service_name: str = "orchestrator-service"
    database_url: str = "postgresql+psycopg://finflow:finflow@localhost:15432/finflow_orchestrator"
    port: int = 8804
    db_pool_size: int = 10
    db_max_overflow: int = 10

    saga_step_timeout_seconds: float = 15.0
    saga_max_attempts: int = 8
    saga_retry_cap_seconds: float = 120.0
    saga_retry_jitter_ratio: float = 0.1

    recovery_interval_seconds: float = 2.0
    recovery_batch_size: int = 100
    gauge_refresh_seconds: float = 15.0


@lru_cache(maxsize=1)
def get_settings() -> OrchestratorSettings:
    return OrchestratorSettings()
