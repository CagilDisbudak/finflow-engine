"""FastAPI application (``uvicorn fraud_service.main:app``). / FastAPI uygulaması.

EDUCATIONAL SIMULATION – not a validated production fraud detector.
EĞİTİM AMAÇLI SİMÜLASYON – doğrulanmış bir üretim dolandırıcılık tespit sistemi değildir.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from finflow_common.chaos import Chaos
from finflow_common.fastapi_support import install_common
from finflow_common.logging import configure_logging, get_logger
from finflow_common.tracing import configure_tracing
from fraud_service import CHAOS_NAME, EDUCATIONAL_DISCLAIMER, SERVICE_NAME
from fraud_service.api import internal, public
from fraud_service.config import get_settings
from fraud_service.db import check_database
from fraud_service.ml.model import get_default_model

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    model = get_default_model()  # warm the cache / önbelleği ısıt
    log.info("fraud_api_started", model_version=model.version if model else "rules-only", educational=True)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    app = FastAPI(
        title="FinFlow Fraud Service (educational simulation)",
        description=EDUCATIONAL_DISCLAIMER,
        version="1.0.0",
        lifespan=lifespan,
    )
    install_common(app, SERVICE_NAME, readiness_checks={"database": check_database},
                   chaos=Chaos(CHAOS_NAME, settings.redis_url))
    app.include_router(public.router, prefix="/api/v1/fraud")
    app.include_router(internal.router, prefix="/internal/v1")
    return app


app = create_app()
