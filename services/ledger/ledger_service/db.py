"""Database engine, sessions, declarative base and messaging tables.

Veritabanı motoru, oturumlar, declarative base ve mesajlaşma (outbox/inbox) tabloları.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from finflow_common.outbox.sqlalchemy import Messaging
from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from ledger_service import SERVICE_NAME
from ledger_service.config import get_settings

#: Deterministic constraint names (the hand-written migration uses exactly these names).
#: Belirleyici kısıt adları (elle yazılmış migration aynı adları kullanır).
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


#: Outbox (``outbox_messages``) and inbox (``processed_events``) models. / Outbox ve inbox modelleri.
messaging = Messaging(Base, SERVICE_NAME)


def make_engine(url: str | None = None) -> Engine:
    settings = get_settings()
    return create_engine(
        url or settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        echo=settings.db_echo,
    )


engine: Engine = make_engine()
SessionLocal: sessionmaker[Session] = sessionmaker(bind=engine, expire_on_commit=False)


def configure_engine(url: str) -> Engine:
    """Re-bind ``SessionLocal`` to another database (tests, tools). / Oturumları başka veritabanına bağlar."""
    global engine
    old = engine
    engine = make_engine(url)
    SessionLocal.configure(bind=engine)
    old.dispose()
    return engine


@contextmanager
def snapshot_session() -> Iterator[Session]:
    """Read-only ``REPEATABLE READ`` session for consistent multi-query reports (reconciliation).

    Mutabakat raporları için tutarlı anlık görüntü sağlayan salt okunur ``REPEATABLE READ`` oturumu.
    """
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        try:
            yield session
        finally:
            session.rollback()


def check_database() -> None:
    """Readiness probe. / Hazırlık kontrolü."""
    with SessionLocal() as session:
        session.execute(text("SELECT 1"))
