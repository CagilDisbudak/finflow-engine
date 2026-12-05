"""Database wiring: engine, session factory, declarative base and messaging tables.

Veritabanı bağlantısı: motor, oturum fabrikası, declarative base ve mesajlaşma tabloları.
No connection is opened at import time. / İçe aktarma sırasında bağlantı açılmaz.
"""

from __future__ import annotations

from finflow_common.outbox.sqlalchemy import Messaging
from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from orchestrator_service.config import get_settings

#: Consumer group, envelope producer name and inbox consumer name. / Tüketici grubu ve üretici adı.
CONSUMER_GROUP = "orchestrator-service"

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


messaging = Messaging(Base, CONSUMER_GROUP)


def make_engine(url: str | None = None, **kwargs: object) -> Engine:
    settings = get_settings()
    options: dict[str, object] = {
        "pool_pre_ping": True,
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
    }
    options.update(kwargs)
    return create_engine(url or settings.database_url, **options)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


engine = make_engine()
SessionLocal = make_session_factory(engine)
