"""Helpers to mint RS256 tokens in tests. / Testlerde RS256 token üretme yardımcıları."""

from __future__ import annotations

import time
import uuid
from functools import lru_cache

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from finflow_common.events.schemas import Role


@lru_cache(maxsize=1)
def generate_test_keypair() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public


def make_token(
    user_id: uuid.UUID | str | None = None,
    role: Role | str = Role.CUSTOMER,
    *,
    email: str | None = "user@example.test",
    ttl: int = 900,
    token_type: str = "access",
    private_key: str | None = None,
    issuer: str = "finflow-identity",
    audience: str = "finflow-api",
) -> str:
    now = int(time.time())
    claims = {
        "sub": str(user_id or uuid.uuid4()),
        "role": str(Role(role)),
        "email": email,
        "iss": issuer,
        "aud": audience,
        "iat": now,
        "exp": now + ttl,
        "jti": uuid.uuid4().hex,
        "type": token_type,
    }
    return jwt.encode(claims, private_key or generate_test_keypair()[0], algorithm="RS256", headers={"kid": "test"})
