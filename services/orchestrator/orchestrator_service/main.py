"""FastAPI application of the Transaction Orchestrator (``uvicorn orchestrator_service.main:app``).

İşlem Orkestratörünün FastAPI uygulaması.
"""

from __future__ import annotations

from fastapi import FastAPI
from finflow_common.chaos import Chaos
from finflow_common.fastapi_support import install_common
from finflow_common.logging import configure_logging
from finflow_common.tracing import configure_tracing
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from orchestrator_service import __version__
from orchestrator_service.api import internal, public
from orchestrator_service.api.deps import build_verifier
from orchestrator_service.config import OrchestratorSettings, get_settings
from orchestrator_service.db import SessionLocal
from orchestrator_service.services.saga_service import SagaService


def create_app(settings: OrchestratorSettings | None = None,
               session_factory: sessionmaker[Session] | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.service_name, settings.log_level)
    configure_tracing(settings.service_name)
    factory = session_factory or SessionLocal

    app = FastAPI(
        title="FinFlow Transaction Orchestrator",
        version=__version__,
        description="Saga orchestration, timeouts, compensation and recovery (educational simulation). / "
                    "Saga orkestrasyonu, zaman aşımları, telafi ve kurtarma (eğitim amaçlı simülasyon).",
    )
    app.state.settings = settings
    app.state.session_factory = factory
    app.state.verifier = build_verifier(settings)
    app.state.saga_service = SagaService(settings)

    def database_ready() -> None:
        with factory() as session:
            session.execute(text("SELECT 1"))

    install_common(app, settings.service_name, readiness_checks={"database": database_ready},
                   chaos=Chaos("orchestrator", settings.redis_url))
    app.include_router(public.router)
    app.include_router(internal.router)
    return app


app = create_app()
