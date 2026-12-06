"""OIDC single sign-on: Authorization Code flow with PKCE (ADR-0012).

OIDC tek oturum açma: PKCE'li Authorization Code akışı (ADR-0012).

1. ``start(redirect_uri)``: checks the redirect URI against the allow-list, stores state + nonce + PKCE verifier
   (single use, ``OIDC_STATE_TTL_SECONDS``) and returns the provider's authorization URL.
2. The browser signs in at the provider and comes back to the frontend with ``code`` and ``state``.
3. ``complete(code, state)``: consumes the state (row lock, deleted in the same transaction → no replay), exchanges
   the code server-to-server (PKCE verifier + client secret), verifies the ID token (signature from the provider's
   JWKS, issuer, audience, expiry, nonce), then links or creates the local user and issues FinFlow tokens.

* A new user is a ``CUSTOMER`` unless ``OIDC_ROLE_MAPPING`` names the e-mail. An existing user is linked by a
  **verified** e-mail and keeps their role – the provider never changes a FinFlow role.
* Locked or inactive users are refused, as with password logins.

1. ``start``: yönlendirme adresini izin listesine göre denetler, state + nonce + PKCE doğrulayıcısını saklar.
2. Tarayıcı sağlayıcıda oturum açar, ``code`` ve ``state`` ile ön yüze döner.
3. ``complete``: state tüketilir (tekrar kullanılamaz), kod sunucudan sunucuya takas edilir, kimlik jetonu
   doğrulanır (imza, issuer, audience, süre, nonce), yerel kullanıcı bağlanır veya oluşturulur.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.envelope import new_event
from finflow_common.events.schemas import AuditOutcome, CustomerRegistered, Role
from finflow_common.logging import get_logger
from finflow_common.outbox.django_app.services import add_to_outbox

from audit.services import emit_audit
from users.metrics import LOGIN_ATTEMPTS
from users.models import CustomerProfile, ExternalIdentity, OidcLoginState, User, UserRole, normalize_email
from users.tokens import issue_token_pair

log = get_logger(__name__)


def enabled() -> bool:
    return bool(settings.OIDC_ENABLED and settings.OIDC_ISSUER and settings.OIDC_CLIENT_ID)


def public_config() -> dict[str, Any]:
    return {"enabled": enabled(), "provider": settings.OIDC_PROVIDER_NAME}


# ------------------------------------------------------------------------------------------------- provider
class OidcProvider:
    """Discovery, token exchange and ID-token verification. Server-side calls use the internal URL.

    Keşif, kod takası ve kimlik jetonu doğrulaması; sunucu çağrıları iç adresi kullanır."""

    def __init__(self) -> None:
        self.issuer = settings.OIDC_ISSUER
        self.internal = settings.OIDC_INTERNAL_URL or self.issuer
        self._discovery: dict[str, Any] | None = None
        self._jwks: jwt.PyJWKClient | None = None

    def _internal(self, url: str) -> str:
        return self.internal + url[len(self.issuer):] if url.startswith(self.issuer) else url

    def discovery(self) -> dict[str, Any]:
        if self._discovery is None:
            r = httpx.get(f"{self.internal}/.well-known/openid-configuration", timeout=5)
            r.raise_for_status()
            self._discovery = r.json()
        return self._discovery

    def authorization_endpoint(self) -> str:
        return str(self.discovery()["authorization_endpoint"])  # the browser uses the public URL

    def exchange(self, code: str, verifier: str, redirect_uri: str) -> dict[str, Any]:
        r = httpx.post(self._internal(str(self.discovery()["token_endpoint"])), timeout=10, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "code_verifier": verifier, "client_id": settings.OIDC_CLIENT_ID,
            "client_secret": settings.OIDC_CLIENT_SECRET,
        })
        if r.status_code >= 400:
            raise ApiError(ErrorCode.INVALID_CREDENTIALS, "The identity provider rejected the login",
                           details={"provider_error": r.text[:200]})
        return r.json()

    def verify(self, id_token: str, nonce: str) -> dict[str, Any]:
        if self._jwks is None:
            self._jwks = jwt.PyJWKClient(self._internal(str(self.discovery()["jwks_uri"])))
        try:
            key = self._jwks.get_signing_key_from_jwt(id_token)
            claims = jwt.decode(id_token, key.key, algorithms=["RS256", "ES256"], audience=settings.OIDC_CLIENT_ID,
                                issuer=self.issuer, options={"require": ["exp", "iat", "sub"]}, leeway=30)
        except jwt.PyJWTError as exc:
            raise ApiError(ErrorCode.INVALID_CREDENTIALS, f"Invalid ID token: {exc}") from exc
        if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise ApiError(ErrorCode.INVALID_CREDENTIALS, "Invalid ID token: nonce mismatch")
        return claims


_provider: OidcProvider | None = None


def provider() -> OidcProvider:
    global _provider
    if _provider is None:
        _provider = OidcProvider()
    return _provider


# --------------------------------------------------------------------------------------------------- flow
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start(redirect_uri: str) -> dict[str, str]:
    if not enabled():
        raise ApiError(ErrorCode.NOT_FOUND, "Single sign-on is not configured")
    if redirect_uri not in settings.OIDC_REDIRECT_URIS:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "redirect_uri is not allowed",
                       details={"redirect_uri": ["not in OIDC_REDIRECT_URIS"]})
    state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    OidcLoginState.objects.filter(created_at__lt=timezone.now() - timedelta(seconds=settings.OIDC_STATE_TTL_SECONDS)
                                  ).delete()
    OidcLoginState.objects.create(state=state, nonce=nonce, code_verifier=verifier, redirect_uri=redirect_uri)
    query = urlencode({
        "response_type": "code", "client_id": settings.OIDC_CLIENT_ID, "redirect_uri": redirect_uri,
        "scope": settings.OIDC_SCOPES, "state": state, "nonce": nonce,
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
    })
    return {"authorization_url": f"{provider().authorization_endpoint()}?{query}", "state": state}


def _consume_state(state: str) -> OidcLoginState:
    with transaction.atomic():
        row = OidcLoginState.objects.select_for_update().filter(state=state).first()
        if row is None:
            raise ApiError(ErrorCode.INVALID_CREDENTIALS, "Unknown or already used login state")
        row.delete()  # single use / tek kullanımlık
    if row.created_at < timezone.now() - timedelta(seconds=settings.OIDC_STATE_TTL_SECONDS):
        raise ApiError(ErrorCode.INVALID_CREDENTIALS, "Login state expired – start again")
    return row


def _mapped_role(email: str) -> str:
    for item in settings.OIDC_ROLE_MAPPING.split(","):
        if "=" in item:
            mail, role = (part.strip() for part in item.split("=", 1))
            if normalize_email(mail) == email and role in UserRole.values:
                return role
    return UserRole.CUSTOMER


def _create_user(email: str, claims: dict[str, Any], ip: str | None) -> User:
    role = _mapped_role(email)
    given = str(claims.get("given_name") or claims.get("name") or email.split("@")[0])[:100]
    user = User.objects.create_user(email=email, password=None, first_name=given,
                                    last_name=str(claims.get("family_name") or "")[:100], role=role)
    if role == UserRole.CUSTOMER:
        CustomerProfile.objects.create(user=user)
        add_to_outbox(new_event(
            "customer.registered",
            CustomerRegistered(customer_id=user.id, role=Role.CUSTOMER, registered_at=user.created_at),
            producer=settings.SERVICE_NAME, key=str(user.id),
        ))
    emit_audit(action="auth.register", resource_type="user", resource_id=user.id, actor=user,
               details={"email": email, "role": role, "method": "oidc"}, ip=ip)
    return user


@dataclass(frozen=True)
class OidcLogin:
    user: User
    tokens: dict[str, Any]
    created: bool


def complete(code: str, state: str, *, ip: str | None) -> OidcLogin:
    if not enabled():
        raise ApiError(ErrorCode.NOT_FOUND, "Single sign-on is not configured")
    row = _consume_state(state)
    claims = provider().verify(provider().exchange(code, row.code_verifier, row.redirect_uri).get("id_token", ""),
                               row.nonce)
    email = normalize_email(str(claims.get("email") or ""))
    verified = bool(claims.get("email_verified"))
    issuer, subject = settings.OIDC_ISSUER, str(claims["sub"])
    created = False
    with transaction.atomic():
        link = ExternalIdentity.objects.select_related("user").filter(provider=issuer, subject=subject).first()
        user = link.user if link else None
        if user is None:
            if not email or not verified:
                LOGIN_ATTEMPTS.labels("oidc_unverified").inc()
                raise ApiError(ErrorCode.INVALID_CREDENTIALS, "The identity provider did not confirm the e-mail")
            user = User.objects.select_for_update().filter(email=email).first()
            if user is None:
                user, created = _create_user(email, claims, ip), True
            link = ExternalIdentity.objects.create(user=user, provider=issuer, subject=subject, email=email)
        if not user.is_active or user.is_locked():
            emit_audit(action="auth.login", resource_type="user", resource_id=user.id, outcome=AuditOutcome.DENIED,
                       details={"method": "oidc", "reason": "ACCOUNT_INACTIVE_OR_LOCKED"}, ip=ip)
            denied = True
        else:
            denied = False
            now = timezone.now()
            link.last_login_at = now
            link.save(update_fields=["last_login_at"])
            user.last_login = now
            user.save(update_fields=["last_login", "updated_at"])
            tokens = issue_token_pair(user)
            emit_audit(action="auth.login", resource_type="user", resource_id=user.id, actor=user,
                       details={"method": "oidc", "provider": settings.OIDC_PROVIDER_NAME, "new_user": created},
                       ip=ip)
    if denied:
        LOGIN_ATTEMPTS.labels("oidc_denied").inc()
        raise ApiError(ErrorCode.INVALID_CREDENTIALS, "Invalid email or password")
    LOGIN_ATTEMPTS.labels("oidc_success").inc()
    log.info("oidc_login_succeeded", user_id=str(user.id), role=user.role, new_user=created)
    return OidcLogin(user, tokens, created)
