"""FastAPI dependencies: DB session, authenticated principal. / FastAPI bağımlılıkları."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy.orm import Session

from finflow_common.auth.tokens import TokenVerifier
from finflow_common.fastapi_support import internal_token_dependency, principal_dependency
from notification_service.config import get_settings
from notification_service.db import SessionLocal


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


@lru_cache(maxsize=1)
def get_verifier() -> TokenVerifier:
    settings = get_settings()
    if settings.jwt_public_key:
        return TokenVerifier(public_key=settings.jwt_public_key, issuer=settings.jwt_issuer,
                             audience=settings.jwt_audience)
    return TokenVerifier(jwks_url=settings.jwks_url, issuer=settings.jwt_issuer, audience=settings.jwt_audience)


get_principal = principal_dependency(get_verifier)
require_internal_token = internal_token_dependency(lambda: get_settings().internal_api_token)
