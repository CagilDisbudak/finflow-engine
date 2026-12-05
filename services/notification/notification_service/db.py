"""Database engine, session factory, declarative base and outbox/inbox models.

Veritabanı motoru, oturum fabrikası, declarative base ve outbox/inbox modelleri.
"""

from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from finflow_common.outbox.sqlalchemy import Messaging
from notification_service import SERVICE_NAME
from notification_service.config import get_settings


class Base(DeclarativeBase):
    pass


engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=10)
SessionLocal = sessionmaker(engine, expire_on_commit=False)
messaging = Messaging(Base, SERVICE_NAME)


def check_database() -> None:
    """Readiness probe. / Hazır olma kontrolü."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
