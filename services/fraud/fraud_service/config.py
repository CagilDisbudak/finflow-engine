"""Fraud service settings (environment based). / Dolandırıcılık servisi ayarları (ortam değişkenleri)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from finflow_common.settings import ServiceSettings

DEFAULT_ARTIFACT_DIR = Path(__file__).resolve().parent / "ml" / "artifacts"


class Settings(ServiceSettings):
    service_name: str = "fraud-service"
    database_url: str = "postgresql+psycopg://finflow:finflow@localhost:15432/finflow_fraud"
    redis_url: str = "redis://localhost:16379/6"
    port: int = 8806

    # ML artifacts / Model dosyaları
    fraud_model_dir: str = str(DEFAULT_ARTIFACT_DIR)
    fraud_model_version: str = "iforest-v1"

    # Optional LLM explanations (never influence decisions). / İsteğe bağlı LLM açıklamaları (kararı etkilemez).
    fraud_llm_provider: Literal["none", "anthropic", "openai_compatible"] = "none"
    fraud_llm_model: str = "claude-opus-5-5"
    anthropic_api_key: str | None = None
    fraud_llm_base_url: str | None = None
    fraud_llm_api_key: str | None = None
    fraud_llm_timeout_seconds: float = 20.0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
