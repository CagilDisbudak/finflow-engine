"""FastAPI dependencies: auth/roles, DB session, model, LLM generator. / FastAPI bağımlılıkları."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from fastapi import Request
from sqlalchemy.orm import Session

from finflow_common.auth.tokens import TokenVerifier
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import internal_token_dependency, principal_dependency, require_roles
from fraud_service.config import get_settings
from fraud_service.db import SessionLocal
from fraud_service.ml.model import AnomalyModel, get_default_model
from fraud_service.services.llm import ExplanationGenerator, build_provider


@lru_cache(maxsize=1)
def get_verifier() -> TokenVerifier:
    settings = get_settings()
    if settings.jwt_public_key:
        return TokenVerifier(public_key=settings.jwt_public_key, issuer=settings.jwt_issuer,
                             audience=settings.jwt_audience)
    return TokenVerifier(jwks_url=settings.jwks_url, issuer=settings.jwt_issuer, audience=settings.jwt_audience)


get_principal = principal_dependency(get_verifier)

#: ARCHITECTURE §10.3 – fraud alerts: FRAUD_ANALYST/ADMIN read-write, OPERATOR/AUDITOR read-only.
READ_ROLES = (Role.FRAUD_ANALYST, Role.ADMIN, Role.OPERATOR, Role.AUDITOR)
WRITE_ROLES = (Role.FRAUD_ANALYST, Role.ADMIN)

require_reader = require_roles(get_principal, *READ_ROLES)
require_writer = require_roles(get_principal, *WRITE_ROLES)
require_admin = require_roles(get_principal, Role.ADMIN)
require_internal = internal_token_dependency(lambda: get_settings().internal_api_token)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def get_model() -> AnomalyModel | None:
    return get_default_model()


def get_explanation_generator() -> ExplanationGenerator:
    return ExplanationGenerator(build_provider(get_settings()))


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None
