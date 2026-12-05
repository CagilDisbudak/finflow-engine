"""RS256 token verification via JWKS (or a static public key in tests).

JWKS (veya testlerde sabit açık anahtar) ile RS256 token doğrulaması.
"""

from __future__ import annotations

import uuid
from typing import Any

import jwt

from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role


class TokenVerifier:
    def __init__(
        self,
        *,
        jwks_url: str | None = None,
        public_key: str | None = None,
        issuer: str = "finflow-identity",
        audience: str = "finflow-api",
        leeway: int = 10,
    ) -> None:
        if not jwks_url and not public_key:
            raise ValueError("TokenVerifier needs jwks_url or public_key")
        self.issuer = issuer
        self.audience = audience
        self.leeway = leeway
        self._public_key = public_key
        self._jwks = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=300, timeout=5) if jwks_url else None

    def _key_for(self, token: str) -> Any:
        if self._public_key:
            return self._public_key
        assert self._jwks is not None
        try:
            return self._jwks.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError as exc:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Identity keys unavailable") from exc
        except jwt.PyJWKClientError as exc:
            raise ApiError(ErrorCode.TOKEN_INVALID, "Unknown signing key") from exc

    def decode(self, token: str, expected_type: str = "access") -> dict[str, Any]:
        try:
            claims = jwt.decode(
                token,
                self._key_for(token),
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise ApiError(ErrorCode.TOKEN_EXPIRED, "Access token expired") from exc
        except jwt.InvalidTokenError as exc:
            raise ApiError(ErrorCode.TOKEN_INVALID, "Invalid token") from exc
        token_type = claims.get("type") or claims.get("token_type")
        if token_type != expected_type:
            raise ApiError(ErrorCode.TOKEN_INVALID, f"Expected a {expected_type} token")
        return claims

    def verify(self, token: str) -> Principal:
        claims = self.decode(token)
        try:
            return Principal(
                user_id=uuid.UUID(str(claims["sub"])),
                role=Role(claims.get("role", "CUSTOMER")),
                email=claims.get("email"),
                token_id=claims.get("jti"),
            )
        except (ValueError, KeyError) as exc:
            raise ApiError(ErrorCode.TOKEN_INVALID, "Malformed token claims") from exc


def bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise ApiError(ErrorCode.AUTHENTICATION_REQUIRED, "Authentication credentials were not provided")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(ErrorCode.TOKEN_INVALID, "Authorization header must be 'Bearer <token>'")
    return token.strip()
