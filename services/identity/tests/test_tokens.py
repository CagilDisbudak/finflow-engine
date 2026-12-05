"""JWT claims, JWKS + finflow_common TokenVerifier, refresh rotation, logout blacklist.

JWT talepleri, JWKS + finflow_common TokenVerifier, refresh yenileme ve çıkışta kara liste.
"""

from __future__ import annotations

import time
import uuid

import jwt
import pytest
from finflow_common.auth.testing import make_token
from finflow_common.auth.tokens import TokenVerifier
from finflow_common.errors import ApiError
from finflow_common.events.schemas import Role
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from tests.helpers import audit_payloads
from users.keys import get_key_material
from users.models import User
from users.tokens import FinflowRefreshToken, issue_token_pair, token_fingerprint

REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
EXPECTED_CLAIMS = {"sub", "role", "email", "iss", "aud", "type", "jti", "iat", "exp"}


def unverified(token: str) -> dict:
    return jwt.decode(token, options={"verify_signature": False})


@pytest.mark.django_db
def test_tokens_carry_exactly_the_contract_claims_and_kid(make_user):
    user = make_user("OPERATOR", email="op@example.test")
    tokens = issue_token_pair(user)
    access, refresh = unverified(tokens["access"]), unverified(tokens["refresh"])

    assert set(access) == EXPECTED_CLAIMS
    assert set(refresh) == EXPECTED_CLAIMS
    assert access["sub"] == str(user.id)
    assert access["role"] == "OPERATOR"
    assert access["email"] == "op@example.test"
    assert access["iss"] == "finflow-identity"
    assert access["aud"] == "finflow-api"
    assert access["type"] == "access"
    assert refresh["type"] == "refresh"
    assert access["exp"] - access["iat"] == 15 * 60
    assert refresh["exp"] - refresh["iat"] == 7 * 24 * 3600
    assert access["jti"] != refresh["jti"]

    header = jwt.get_unverified_header(tokens["access"])
    assert header["alg"] == "RS256"
    assert header["kid"] == get_key_material().kid

    outstanding = OutstandingToken.objects.get(jti=refresh["jti"])
    assert outstanding.token == token_fingerprint(tokens["refresh"])  # hash only, not the bearer secret


@pytest.mark.django_db(transaction=True)
def test_finflow_common_token_verifier_accepts_tokens_via_jwks(live_server, make_user):
    """Proof for every other service: TokenVerifier + our JWKS endpoint verify identity's tokens."""
    user = make_user("FRAUD_ANALYST", email="fa@example.test")
    tokens = issue_token_pair(user)
    verifier = TokenVerifier(jwks_url=f"{live_server.url}/.well-known/jwks.json",
                             issuer="finflow-identity", audience="finflow-api")

    principal = verifier.verify(tokens["access"])
    assert principal.user_id == user.id
    assert principal.role is Role.FRAUD_ANALYST
    assert principal.email == "fa@example.test"
    assert principal.token_id == unverified(tokens["access"])["jti"]
    assert verifier.decode(tokens["refresh"], expected_type="refresh")["sub"] == str(user.id)

    with pytest.raises(ApiError) as wrong_type:
        verifier.verify(tokens["refresh"])  # refresh tokens are not access tokens
    assert wrong_type.value.code == "TOKEN_INVALID"

    foreign = make_token(user.id, Role.ADMIN)  # signed by another key with kid "test"
    with pytest.raises(ApiError) as unknown_key:
        verifier.verify(foreign)
    assert unknown_key.value.code == "TOKEN_INVALID"


@pytest.mark.django_db
def test_static_public_key_verification_and_audience_check(make_user):
    user = make_user()
    access = issue_token_pair(user)["access"]
    material = get_key_material()
    assert TokenVerifier(public_key=material.public_pem).verify(access).user_id == user.id
    with pytest.raises(ApiError):
        TokenVerifier(public_key=material.public_pem, audience="someone-else").verify(access)


@pytest.mark.django_db
def test_refresh_rotates_and_old_refresh_is_rejected(api_client, make_user):
    user = make_user()
    first = issue_token_pair(user)

    rotated = api_client.post(REFRESH, {"refresh": first["refresh"]}, format="json")
    assert rotated.status_code == 200, rotated.json()
    second = rotated.json()["tokens"]
    assert second["refresh"] != first["refresh"]
    assert unverified(second["access"])["sub"] == str(user.id)
    assert BlacklistedToken.objects.filter(token__jti=unverified(first["refresh"])["jti"]).exists()

    reused = api_client.post(REFRESH, {"refresh": first["refresh"]}, format="json")
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "TOKEN_INVALID"

    # Re-use is treated as theft: the newer refresh token is revoked as well.
    # Yeniden kullanım hırsızlık sayılır: yeni refresh token da iptal edilir.
    after_reuse = api_client.post(REFRESH, {"refresh": second["refresh"]}, format="json")
    assert after_reuse.status_code == 401
    denied = [p for p in audit_payloads("auth.refresh") if p["outcome"] == "DENIED"]
    assert denied[0]["details"]["reason"] == "REFRESH_TOKEN_REUSE"
    assert denied[0]["details"]["revoked_tokens"] == 1


@pytest.mark.django_db
def test_refresh_reflects_current_role_and_rejects_inactive_users(api_client, make_user):
    user = make_user()
    tokens = issue_token_pair(user)
    User.objects.filter(pk=user.pk).update(role="AUDITOR")
    refreshed = api_client.post(REFRESH, {"refresh": tokens["refresh"]}, format="json").json()["tokens"]
    assert unverified(refreshed["access"])["role"] == "AUDITOR"

    User.objects.filter(pk=user.pk).update(is_active=False)
    response = api_client.post(REFRESH, {"refresh": refreshed["refresh"]}, format="json")
    assert response.status_code == 401


@pytest.mark.django_db
def test_concurrent_rotation_loser_is_treated_as_reuse(make_user):
    """Two requests passed the blacklist check with the same token; only one may rotate."""
    from users import services

    user = make_user()
    raw = issue_token_pair(user)["refresh"]
    token = FinflowRefreshToken(raw)
    assert token.blacklist_once(user) is True  # the "winner"
    assert token.blacklist_once(user) is False  # the "loser" sees the existing blacklist row
    with pytest.raises(ApiError) as exc:
        services.refresh_tokens(raw, ip=None)
    assert exc.value.code == "TOKEN_INVALID"


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["access", "garbage", "foreign", "expired", "unknown_user"])
def test_refresh_rejects_invalid_tokens(api_client, make_user, kind):
    user = make_user()
    material = get_key_material()
    now = int(time.time())
    if kind == "access":
        raw = issue_token_pair(user)["access"]
    elif kind == "garbage":
        raw = "not-a-jwt"
    elif kind == "foreign":
        raw = make_token(user.id, token_type="refresh")
    else:
        claims = {"sub": str(user.id if kind == "expired" else uuid.uuid4()), "role": "CUSTOMER",
                  "email": user.email, "iss": "finflow-identity", "aud": "finflow-api", "type": "refresh",
                  "jti": uuid.uuid4().hex, "iat": now - 100, "exp": now - 50 if kind == "expired" else now + 50}
        raw = jwt.encode(claims, material.private_pem, algorithm="RS256", headers={"kid": material.kid})
    response = api_client.post(REFRESH, {"refresh": raw}, format="json")
    assert response.status_code == 401
    expected = "TOKEN_EXPIRED" if kind == "expired" else "TOKEN_INVALID"
    assert response.json()["error"]["code"] == expected


@pytest.mark.django_db
def test_logout_blacklists_refresh_token(api_client, make_user):
    user = make_user()
    tokens = issue_token_pair(user)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")

    assert api_client.post(LOGOUT, {"refresh": tokens["refresh"]}, format="json").status_code == 204
    assert api_client.post(LOGOUT, {"refresh": tokens["refresh"]}, format="json").status_code == 204  # idempotent

    api_client.credentials()
    response = api_client.post(REFRESH, {"refresh": tokens["refresh"]}, format="json")
    assert response.status_code == 401
    [audit] = audit_payloads("auth.logout")
    assert audit["actor_id"] == str(user.id)


@pytest.mark.django_db
def test_logout_requires_authentication_and_own_token(api_client, make_user):
    alice, mallory = make_user(), make_user()
    alice_tokens, mallory_tokens = issue_token_pair(alice), issue_token_pair(mallory)

    anonymous = api_client.post(LOGOUT, {"refresh": alice_tokens["refresh"]}, format="json")
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"

    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {mallory_tokens['access']}")
    forbidden = api_client.post(LOGOUT, {"refresh": alice_tokens["refresh"]}, format="json")
    assert forbidden.status_code == 403
    assert not BlacklistedToken.objects.filter(token__jti=unverified(alice_tokens["refresh"])["jti"]).exists()

    invalid = api_client.post(LOGOUT, {"refresh": "garbage"}, format="json")
    assert invalid.status_code == 401


@pytest.mark.django_db
def test_logout_with_expired_refresh_is_a_no_op(api_client, make_user):
    user = make_user()
    material = get_key_material()
    now = int(time.time())
    expired = jwt.encode({"sub": str(user.id), "role": "CUSTOMER", "email": user.email, "iss": "finflow-identity",
                          "aud": "finflow-api", "type": "refresh", "jti": uuid.uuid4().hex, "iat": now - 100,
                          "exp": now - 50}, material.private_pem, algorithm="RS256", headers={"kid": material.kid})
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token_pair(user)['access']}")
    assert api_client.post(LOGOUT, {"refresh": expired}, format="json").status_code == 204


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("header", "code"),
    [
        ("Bearer not-a-jwt", "TOKEN_INVALID"),
        ("Basic dXNlcjpwYXNz", "TOKEN_INVALID"),
        (None, "AUTHENTICATION_REQUIRED"),
    ],
)
def test_protected_endpoint_rejects_bad_credentials(api_client, header, code):
    if header:
        api_client.credentials(HTTP_AUTHORIZATION=header)
    response = api_client.get(ME)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == code


@pytest.mark.django_db
def test_tokens_signed_by_another_key_are_rejected(api_client, make_user):
    user = make_user("ADMIN")
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(user.id, Role.ADMIN)}")
    response = api_client.get("/api/v1/users")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "TOKEN_INVALID"


@pytest.mark.django_db
def test_expired_access_token_is_rejected(api_client, make_user):
    user = make_user()
    material = get_key_material()
    token = make_token(user.id, private_key=material.private_pem, ttl=-60)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    response = api_client.get(ME)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "TOKEN_EXPIRED"
