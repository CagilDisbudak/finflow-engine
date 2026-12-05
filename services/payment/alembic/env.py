"""Alembic environment. Migrations are hand-written (incl. triggers); metadata is used for diff checks only.

Alembic ortamı. Göçler elle yazılır (tetikleyiciler dahil); metadata yalnızca fark kontrolü içindir.
A PostgreSQL advisory lock serialises concurrent ``alembic upgrade`` runs (several API replicas).
PostgreSQL advisory lock eşzamanlı göç çalıştırmalarını sıraya koyar.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool, text

from payment_service import models  # noqa: F401 - registers the ORM tables on Base.metadata
from payment_service.config import get_settings
from payment_service.db import Base

config = context.config
target_metadata = Base.metadata
#: Arbitrary constant identifying the payment-service migration lock. / Göç kilidi kimliği.
MIGRATION_LOCK_ID = 880_3001


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True,
                      dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:id)"), {"id": MIGRATION_LOCK_ID})
        connection.commit()
        try:
            context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": MIGRATION_LOCK_ID})
            connection.commit()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
