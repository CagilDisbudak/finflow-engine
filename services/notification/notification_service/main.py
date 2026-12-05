"""FastAPI application of the notification service (``uvicorn notification_service.main:app``).

Bildirim servisinin FastAPI uygulaması.
"""

from __future__ import annotations

from fastapi import FastAPI

from finflow_common.chaos import Chaos
from finflow_common.fastapi_support import install_common
from finflow_common.logging import configure_logging
from finflow_common.tracing import configure_tracing
from notification_service import CHAOS_NAME, SERVICE_NAME
from notification_service.api import internal, public
from notification_service.config import get_settings
from notification_service.db import check_database


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    app = FastAPI(
        title="FinFlow Notification Service",
        version="1.0.0",
        description="In-app and simulated e-mail notifications (educational simulation). / "
        "Uygulama içi ve simüle e-posta bildirimleri (eğitim amaçlı simülasyon).",
    )
    install_common(app, SERVICE_NAME, readiness_checks={"database": check_database},
                   chaos=Chaos(CHAOS_NAME, settings.redis_url))
    app.include_router(public.router, prefix="/api/v1/notifications")
    app.include_router(internal.router, prefix="/internal/v1")
    return app


app = create_app()
