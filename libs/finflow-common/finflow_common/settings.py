"""Environment-based base settings. / Ortam değişkenlerine dayalı temel ayarlar.

Secrets are never hard-coded; ``.env.example`` documents every variable.
Gizli bilgiler koda gömülmez; tüm değişkenler ``.env.example`` içinde belgelenir.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class ServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", case_sensitive=False)

    service_name: str = "finflow-service"
    environment: str = "local"
    database_url: str = "postgresql+psycopg://finflow:finflow@localhost:15432/finflow"
    redis_url: str = "redis://localhost:16379/0"
    kafka_bootstrap_servers: str = "localhost:19094"
    kafka_max_retries: int = 5
    jwks_url: str = "http://localhost:8801/.well-known/jwks.json"
    jwt_public_key: str | None = None
    jwt_issuer: str = "finflow-identity"
    jwt_audience: str = "finflow-api"
    internal_api_token: str = "change-me-internal-token"
    chaos_enabled: bool = False
    log_level: str = "INFO"
