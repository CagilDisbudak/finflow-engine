"""FastAPI dependencies: DB session, authenticated principal, internal token. / FastAPI bağımlılıkları."""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from typing import Annotated

from fastapi import Header, Request
from finflow_common.auth.principal import Principal
from finflow_common.auth.tokens import TokenVerifier, bearer_token
from finflow_common.errors import ApiError, ErrorCode
from sqlalchemy.orm import Session

from orchestrator_service.config import OrchestratorSettings
from orchestrator_service.services.saga_service import SagaService


def build_verifier(settings: OrchestratorSettings) -> TokenVerifier:
    """Static public key in tests (``JWT_PUBLIC_KEY``), JWKS otherwise. / Testte sabit anahtar, aksi hâlde JWKS."""
    if settings.jwt_public_key:
        return TokenVerifier(public_key=settings.jwt_public_key, issuer=settings.jwt_issuer,
                             audience=settings.jwt_audience)
    return TokenVerifier(jwks_url=settings.jwks_url, issuer=settings.jwt_issuer, audience=settings.jwt_audience)


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_saga_service(request: Request) -> SagaService:
    return request.app.state.saga_service  # type: ignore[no-any-return]


def get_principal(request: Request, authorization: Annotated[str | None, Header()] = None) -> Principal:
    verifier: TokenVerifier = request.app.state.verifier
    return verifier.verify(bearer_token(authorization))


def require_internal(request: Request, x_internal_token: Annotated[str | None, Header()] = None) -> None:
    expected: str = request.app.state.settings.internal_api_token
    if not x_internal_token or not hmac.compare_digest(x_internal_token.encode(), expected.encode()):
        raise ApiError(ErrorCode.PERMISSION_DENIED, "Invalid internal token")
