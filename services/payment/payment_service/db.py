"""Database engine, session factory, declarative base and the outbox/inbox models.

Veritabanı motoru, oturum fabrikası, declarative base ve outbox/inbox modelleri.
All sessions use ``READ COMMITTED`` + explicit row locks; timestamps are handled in UTC.
Tüm oturumlar ``READ COMMITTED`` + açık satır kilitleri kullanır; zamanlar UTC'dir.
"""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from finflow_common.outbox.sqlalchemy import Messaging
from payment_service import SERVICE_NAME
from payment_service.config import get_settings

#: Consumer group / inbox consumer name. / Tüketici grubu ve inbox tüketici adı.
CONSUMER = SERVICE_NAME


class Base(DeclarativeBase):
    pass


#: Shared ``outbox_messages`` / ``processed_events`` tables (ARCHITECTURE §9.1).
messaging = Messaging(Base, SERVICE_NAME)


def make_engine(url: str | None = None) -> Engine:
    settings = get_settings()
    return create_engine(
        url or settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        connect_args={"options": "-c timezone=UTC"},
    )


engine: Engine = make_engine()
SessionLocal: sessionmaker[Session] = sessionmaker(engine, expire_on_commit=False)
