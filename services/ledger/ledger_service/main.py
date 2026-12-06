"""FastAPI application of the ledger service (``uvicorn ledger_service.main:app``).

Defter servisinin FastAPI uygulaması.
"""

from __future__ import annotations

from fastapi import FastAPI
from finflow_common.chaos import Chaos
from finflow_common.fastapi_support import install_common
from finflow_common.logging import configure_logging
from finflow_common.tracing import configure_tracing

from ledger_service import CHAOS_NAME, SERVICE_NAME, __version__
from ledger_service.api import fx as fx_api
from ledger_service.api import internal, public
from ledger_service.config import get_settings
from ledger_service.db import check_database


def create_app(*, chaos: Chaos | None = None) -> FastAPI:
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    app = FastAPI(
        title="FinFlow Ledger Service",
        version=__version__,
        description=(
            "Double-entry ledger – financial source of truth (educational simulation, no real money).\n\n"
            "Çift taraflı defter – finansal doğruluk kaynağı (eğitim amaçlı simülasyon, gerçek para yok)."
        ),
    )
    install_common(
        app,
        SERVICE_NAME,
        readiness_checks={"database": check_database},
        chaos=chaos if chaos is not None else Chaos(CHAOS_NAME, settings.redis_url),
    )
    app.include_router(public.router)
    app.include_router(internal.router)
    app.include_router(fx_api.router)
    return app


app = create_app()
