"""FastAPI application (``uvicorn payment_service.main:app``). / FastAPI uygulaması.

``create_app`` wires the application services; tests pass their own collaborators (account client,
response cache, chaos) through its keyword arguments.
``create_app`` uygulama servislerini bağlar; testler kendi bileşenlerini parametrelerle verir.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from finflow_common.chaos import Chaos
from finflow_common.fastapi_support import install_common
from finflow_common.logging import configure_logging
from finflow_common.tracing import configure_tracing
from payment_service import CHAOS_NAME, SERVICE_NAME
from payment_service.api import fx as fx_api
from payment_service.api import internal, public
from payment_service.config import Settings, get_settings
from payment_service.db import SessionLocal, messaging
from payment_service.services.accounts import AccountResolver, AccountServiceClient
from payment_service.services.idempotency import IdempotencyService, RedisResponseCache, ResponseCache
from payment_service.services.internal_queries import InternalQueries
from payment_service.services.lifecycle import PaymentLifecycle
from payment_service.services.payments import PaymentApplicationService, crash_after_commit

_DEFAULT: Any = object()


def create_app(
    *,
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
    account_client: AccountServiceClient | None = _DEFAULT,
    cache: ResponseCache | None = _DEFAULT,
    chaos: Chaos | None = _DEFAULT,
) -> FastAPI:
    settings = settings or get_settings()
    session_factory = session_factory or SessionLocal
    if chaos is _DEFAULT:
        chaos = Chaos(CHAOS_NAME, redis_url=settings.redis_url)
    if account_client is _DEFAULT:
        account_client = (
            AccountServiceClient(settings.account_service_url, settings.internal_api_token,
                                 timeout=settings.account_service_timeout_seconds,
                                 attempts=settings.account_service_attempts)
            if settings.account_service_url else None
        )
    if cache is _DEFAULT:
        cache = RedisResponseCache(settings.redis_url) if settings.idempotency_cache_enabled else None

    lifecycle = PaymentLifecycle(messaging)
    idempotency = IdempotencyService(
        session_factory, ttl_hours=settings.idempotency_ttl_hours, cache=cache,
        cache_ttl_seconds=settings.idempotency_cache_ttl_seconds, after_commit=lambda: crash_after_commit(chaos),
    )
    payments = PaymentApplicationService(
        session_factory, settings=settings, accounts=AccountResolver(account_client), idempotency=idempotency,
        lifecycle=lifecycle, messaging=messaging, chaos=chaos,
    )

    app = FastAPI(
        title="FinFlow Payment Service",
        version="0.1.0",
        description="Payments, idempotency, lifecycle state machine and scheduled transfers "
                    "(educational simulation, no real money). / Ödemeler, idempotency, durum makinesi.",
    )
    app.state.settings = settings
    app.state.payments = payments
    app.state.idempotency = idempotency
    app.state.queries = InternalQueries(session_factory, messaging)
    app.state.chaos = chaos

    def check_database() -> None:
        with session_factory() as session:
            session.execute(text("SELECT 1"))

    install_common(app, SERVICE_NAME, readiness_checks={"database": check_database}, chaos=chaos)
    app.include_router(fx_api.router)  # before /{payment_id} / önce kaydedilmeli
    app.include_router(public.router)
    app.include_router(internal.router)
    return app


def _default_app() -> FastAPI:
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    return create_app(settings=settings)


app = _default_app()
