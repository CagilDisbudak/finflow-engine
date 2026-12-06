"""OIDC single sign-on: PKCE start, state/nonce, ID-token verification, linking, roles (ADR-0012).

OIDC tek oturum açma: PKCE başlangıcı, state/nonce, kimlik jetonu doğrulaması, bağlama, roller."""

from __future__ import annotations

import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.helpers import audit_payloads, outbox_envelopes
from users import oidc
from users.models import ExternalIdentity, OidcLoginState, User, UserRole

pytestmark = pytest.mark.django_db

ISSUER = "http://sso.test/dex"
REDIRECT = "http://localhost:5173/auth/callback"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _Key:
    key = KEY.public_key()


class FakeProvider(oidc.OidcProvider):
    """Real verification, fake transport: the "provider" signs ID tokens with KEY.
    Gerçek doğrulama, sahte taşıma: "sağlayıcı" kimlik jetonlarını KEY ile imzalar."""

    def __init__(self) -> None:
        super().__init__()
        self._discovery = {"authorization_endpoint": f"{ISSUER}/auth", "token_endpoint": f"{ISSUER}/token",
                           "jwks_uri": f"{ISSUER}/keys"}
        self._jwks = type("J", (), {"get_signing_key_from_jwt": staticmethod(lambda _t: _Key())})()
        self.claims: dict[str, Any] = {}
        self.exchanges: list[tuple[str, str]] = []

    def exchange(self, code: str, verifier: str, redirect_uri: str) -> dict[str, Any]:
        self.exchanges.append((code, verifier))
        return {"id_token": jwt.encode(self.claims, KEY, algorithm="RS256")}


@pytest.fixture
def sso(settings: Any) -> FakeProvider:
    settings.OIDC_ENABLED = True
    settings.OIDC_ISSUER = ISSUER
    settings.OIDC_CLIENT_ID = "finflow"
    settings.OIDC_CLIENT_SECRET = "secret"
    settings.OIDC_REDIRECT_URIS = [REDIRECT]
    settings.OIDC_PROVIDER_NAME = "Dex"
    settings.OIDC_ROLE_MAPPING = "boss@finflow.local=ADMIN"
    fake = FakeProvider()
    oidc._provider = fake
    yield fake
    oidc._provider = None


def _start(api_client) -> dict[str, str]:
    r = api_client.post("/api/v1/auth/oidc/start", {"redirect_uri": REDIRECT}, format="json")
    assert r.status_code == 200, r.content
    return r.json()


def _login(api_client, sso: FakeProvider, *, email="sso.user@finflow.local", sub=None, verified=True, **over):
    started = _start(api_client)
    params = parse_qs(urlparse(started["authorization_url"]).query)
    now = int(time.time())
    sso.claims = {"iss": ISSUER, "aud": "finflow", "sub": sub or f"sub-{email}", "email": email,
                  "email_verified": verified, "nonce": params["nonce"][0], "iat": now, "exp": now + 300,
                  "name": "Sso", **over}
    return api_client.post("/api/v1/auth/oidc/callback", {"code": "code-1", "state": started["state"]},
                           format="json"), params


def test_config_reports_whether_sso_is_available(api_client, sso, settings):
    assert api_client.get("/api/v1/auth/oidc/config").json() == {"enabled": True, "provider": "Dex"}
    settings.OIDC_ENABLED = False
    assert api_client.get("/api/v1/auth/oidc/config").json()["enabled"] is False
    assert api_client.post("/api/v1/auth/oidc/start", {"redirect_uri": REDIRECT}, format="json").status_code == 404


def test_start_uses_pkce_and_an_allow_listed_redirect(api_client, sso):
    bad = api_client.post("/api/v1/auth/oidc/start", {"redirect_uri": "https://evil.example/cb"}, format="json")
    assert bad.status_code == 400
    started = _start(api_client)
    params = parse_qs(urlparse(started["authorization_url"]).query)
    assert started["authorization_url"].startswith(f"{ISSUER}/auth?")
    assert params["code_challenge_method"] == ["S256"]
    assert params["redirect_uri"] == [REDIRECT]
    row = OidcLoginState.objects.get(state=started["state"])
    assert params["nonce"] == [row.nonce]
    assert "code_verifier" not in params


def test_first_login_creates_a_customer_and_links_the_subject(api_client, sso):
    r, _ = _login(api_client, sso)
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["new_user"] is True
    assert body["user"]["role"] == "CUSTOMER"
    user = User.objects.get(email="sso.user@finflow.local")
    assert not user.has_usable_password()
    assert ExternalIdentity.objects.filter(user=user, provider=ISSUER).count() == 1
    assert [e.payload["customer_id"] for e in outbox_envelopes("customer.registered")] == [str(user.id)]
    assert any(a["details"].get("method") == "oidc" for a in audit_payloads("auth.login"))
    me = api_client.get("/api/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {body['tokens']['access']}")
    assert me.status_code == 200
    assert me.json()["email"] == "sso.user@finflow.local"
    again, _ = _login(api_client, sso)
    assert again.status_code == 200
    assert again.json()["new_user"] is False
    assert User.objects.filter(email="sso.user@finflow.local").count() == 1


def test_the_state_is_single_use(api_client, sso):
    started = _start(api_client)
    params = parse_qs(urlparse(started["authorization_url"]).query)
    now = int(time.time())
    sso.claims = {"iss": ISSUER, "aud": "finflow", "sub": "s1", "email": "a@finflow.local", "email_verified": True,
                  "nonce": params["nonce"][0], "iat": now, "exp": now + 300}
    body = {"code": "c", "state": started["state"]}
    assert api_client.post("/api/v1/auth/oidc/callback", body, format="json").status_code == 200
    assert api_client.post("/api/v1/auth/oidc/callback", body, format="json").status_code == 401


@pytest.mark.parametrize("override", [
    {"nonce": "forged"},
    {"aud": "someone-else"},
    {"iss": "http://other-issuer"},
    {"exp": int(time.time()) - 3600},
])
def test_invalid_id_tokens_are_refused(api_client, sso, override):
    r, _ = _login(api_client, sso, **override)
    assert r.status_code == 401
    assert not User.objects.filter(email="sso.user@finflow.local").exists()


def test_unverified_email_never_creates_or_links(api_client, sso, make_user):
    make_user(UserRole.CUSTOMER, email="taken@finflow.local")
    r, _ = _login(api_client, sso, email="taken@finflow.local", verified=False)
    assert r.status_code == 401
    assert not ExternalIdentity.objects.exists()


def test_existing_user_is_linked_and_keeps_their_role(api_client, sso, make_user):
    staff = make_user(UserRole.AUDITOR, email="auditor.sso@finflow.local")
    customer = make_user(UserRole.CUSTOMER, email="boss@finflow.local")  # mapped to ADMIN – but already exists
    for user in (staff, customer):
        r, _ = _login(api_client, sso, email=user.email)
        assert r.status_code == 200
        assert r.json()["user"]["role"] == user.role
    assert User.objects.get(pk=customer.pk).role == UserRole.CUSTOMER


def test_role_mapping_applies_to_new_users(api_client, sso):
    r, _ = _login(api_client, sso, email="boss@finflow.local")
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "ADMIN"
    assert outbox_envelopes("customer.registered") == []  # staff are not customers


def test_inactive_users_are_refused(api_client, sso, make_user):
    user = make_user(UserRole.CUSTOMER, email="gone@finflow.local")
    user.is_active = False
    user.save(update_fields=["is_active"])
    r, _ = _login(api_client, sso, email="gone@finflow.local", sub=str(uuid.uuid4()))
    assert r.status_code == 401
