"""FastAPI dependencies: sessions, authentication, roles, internal token. / FastAPI bağımlılıkları."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from finflow_common.auth.principal import STAFF_ROLES
from finflow_common.auth.tokens import TokenVerifier
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import internal_token_dependency, principal_dependency, require_roles
from sqlalchemy import text
from sqlalchemy.orm import Session

from ledger_service import db
from ledger_service.config import get_settings
from ledger_service.shards import registry


@lru_cache(maxsize=1)
def token_verifier() -> TokenVerifier:
    """RS256 verifier: static public key (tests) or the identity JWKS. / RS256 doğrulayıcı."""
    settings = get_settings()
    return TokenVerifier(
        public_key=settings.jwt_public_key or None,
        jwks_url=None if settings.jwt_public_key else settings.jwks_url,
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )


get_principal = principal_dependency(token_verifier)
#: Ledger explorer for staff (ARCHITECTURE §10.3). / Personel için defter gezgini.
require_staff = require_roles(get_principal, *sorted(STAFF_ROLES))
#: Trial balance: OPERATOR, AUDITOR, ADMIN (docs/api.md §5). / Mizan yetkisi.
require_trial_balance = require_roles(get_principal, Role.OPERATOR, Role.AUDITOR, Role.ADMIN)
require_internal = internal_token_dependency(lambda: get_settings().internal_api_token)


def get_session() -> Iterator[Session]:
    """Short read-only unit of work per request. / İstek başına kısa salt okunur iş birimi."""
    with db.SessionLocal() as session:
        try:
            yield session
        finally:
            session.rollback()


def get_shard_sessions() -> Iterator[dict[int, Session]]:
    """One read-only session per ledger shard (ADR-0015). / Parça başına bir salt okunur oturum."""
    with registry().read_sessions() as sessions:
        try:
            yield sessions
        finally:
            for session in sessions.values():
                session.rollback()


def get_snapshot_shard_sessions() -> Iterator[dict[int, Session]]:
    """``REPEATABLE READ`` per shard (each shard is consistent in itself). / Parça başına anlık görüntü."""
    with registry().read_sessions() as sessions:
        for session in sessions.values():
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        try:
            yield sessions
        finally:
            for session in sessions.values():
                session.rollback()


def get_snapshot_session() -> Iterator[Session]:
    """``REPEATABLE READ`` snapshot for multi-query reports. / Çok sorgulu raporlar için anlık görüntü."""
    with db.snapshot_session() as session:
        yield session
