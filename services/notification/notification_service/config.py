"""Notification service settings (environment based). / Bildirim servisi ayarları (ortam değişkenleri)."""

from __future__ import annotations

from functools import lru_cache

from finflow_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "notification-service"
    database_url: str = "postgresql+psycopg://finflow:finflow@localhost:15432/finflow_notification"
    redis_url: str = "redis://localhost:16379/7"
    port: int = 8807


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
