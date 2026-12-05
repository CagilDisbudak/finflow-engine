"""SimpleJWT token classes signing RS256 tokens with this service's key and a ``kid`` header.

Bu servisin anahtarıyla ve ``kid`` başlığıyla RS256 imzalayan SimpleJWT token sınıfları.

Claims (ARCHITECTURE §10.1) / Talepler: ``sub``, ``role``, ``email``, ``iss``, ``aud``, ``type``, ``jti``,
``iat``, ``exp`` – nothing else (no password hash, no PII beyond the e-mail).
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from typing import Any

import jwt
from django.conf import settings
from rest_framework_simplejwt.backends import TokenBackend
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken
from rest_framework_simplejwt.utils import datetime_from_epoch

from users.keys import get_key_material


class KidTokenBackend(TokenBackend):
    """TokenBackend that adds the key id (RFC 7638 thumbprint) to the JOSE header."""

    def __init__(self, *, kid: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.kid = kid

    def encode(self, payload: dict[str, Any]) -> str:
        jwt_payload = payload.copy()
        if self.audience is not None:
            jwt_payload["aud"] = self.audience
        if self.issuer is not None:
            jwt_payload["iss"] = self.issuer
        return jwt.encode(
            jwt_payload,
            self.prepared_signing_key,
            algorithm=self.algorithm,
            headers={"kid": self.kid},
            json_encoder=self.json_encoder,
        )


@lru_cache(maxsize=1)
def get_token_backend() -> KidTokenBackend:
    material = get_key_material()
    return KidTokenBackend(
        kid=material.kid,
        algorithm="RS256",
        signing_key=material.private_pem,
        verifying_key=material.public_pem,
        audience=settings.JWT_AUDIENCE,
        issuer=settings.JWT_ISSUER,
        leeway=settings.JWT_LEEWAY_SECONDS,
    )


class RefreshTokenReusedError(TokenError):
    """A refresh token that was already rotated/blacklisted was presented again.

    Carries the (signature-verified) payload so the caller can react, e.g. revoke the user's sessions.
    """

    def __init__(self, message: str, payload: dict[str, Any]) -> None:
        super().__init__(message)
        self.payload = payload


def _identity_claims(token: Any, user: Any) -> None:
    token["sub"] = str(user.id)
    token["role"] = str(user.role)
    token["email"] = user.email


def token_fingerprint(raw: str) -> str:
    """Store a hash instead of the bearer secret in ``OutstandingToken.token``.

    Veritabanında token'ın kendisi değil, özeti saklanır (DB okunsa bile token çalınamaz).
    """
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


class FinflowAccessToken(AccessToken):
    @property
    def token_backend(self) -> TokenBackend:  # type: ignore[override]
        return get_token_backend()

    @classmethod
    def for_identity(cls, user: Any) -> FinflowAccessToken:
        token = cls()
        _identity_claims(token, user)
        return token


class FinflowRefreshToken(RefreshToken):
    access_token_class = FinflowAccessToken

    @property
    def token_backend(self) -> TokenBackend:  # type: ignore[override]
        return get_token_backend()

    def check_blacklist(self) -> None:
        if BlacklistedToken.objects.filter(token__jti=self.payload["jti"]).exists():
            raise RefreshTokenReusedError("Token is blacklisted", dict(self.payload))

    @classmethod
    def for_identity(cls, user: Any) -> FinflowRefreshToken:
        """New refresh token registered in the outstanding list (needed for blacklisting)."""
        token = cls()
        _identity_claims(token, user)
        OutstandingToken.objects.create(
            user=user,
            jti=token["jti"],
            token=token_fingerprint(str(token)),
            created_at=token.current_time,
            expires_at=datetime_from_epoch(token["exp"]),
        )
        return token

    def outstanding_record(self, user: Any | None) -> OutstandingToken:
        """Locked outstanding row for this token (created when missing). Call inside a transaction."""
        record, _ = OutstandingToken.objects.select_for_update().get_or_create(
            jti=self.payload["jti"],
            defaults={
                "user": user,
                "created_at": self.current_time,
                "token": token_fingerprint(str(self.token)),
                "expires_at": datetime_from_epoch(self.payload["exp"]),
            },
        )
        return record

    def blacklist_once(self, user: Any | None) -> bool:
        """Blacklist atomically; ``False`` if it was already blacklisted (concurrent reuse).

        Atomik kara listeye alma; zaten listedeyse ``False`` (eşzamanlı yeniden kullanım).
        """
        record = self.outstanding_record(user)
        _, created = BlacklistedToken.objects.get_or_create(token=record)
        return created


def access_lifetime_seconds() -> int:
    return int(FinflowAccessToken.lifetime.total_seconds())  # type: ignore[union-attr]


def issue_token_pair(user: Any) -> dict[str, Any]:
    """Mint an access + refresh pair from the user's *current* DB state (role changes apply on refresh)."""
    refresh = FinflowRefreshToken.for_identity(user)
    access = FinflowAccessToken.for_identity(user)
    return {
        "access": str(access),
        "refresh": str(refresh),
        "token_type": "Bearer",
        "expires_in": access_lifetime_seconds(),
    }
