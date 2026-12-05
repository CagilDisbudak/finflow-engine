"""Identity application services: registration, login + lockout, token rotation, profile, user admin.

Kimlik uygulama servisleri: kayıt, giriş + kilitleme, token yenileme, profil, kullanıcı yönetimi.

Every state change and its outbox events (``customer.registered``, ``audit.recorded``) are written in ONE
database transaction. Errors are raised only *after* the transaction committed, so failed-login counters
and failure audit records are never rolled back.
Her durum değişikliği ve outbox olayları tek bir işlemde yazılır; hatalar işlem kaydedildikten sonra
fırlatılır, böylece başarısız giriş sayaçları ve denetim kayıtları geri alınmaz.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode, NotFound
from finflow_common.events.envelope import new_event
from finflow_common.events.schemas import AuditOutcome, CustomerRegistered, Role
from finflow_common.logging import get_logger
from finflow_common.outbox.django_app.services import add_to_outbox
from rest_framework_simplejwt.exceptions import ExpiredTokenError, TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from audit.services import emit_audit
from users.metrics import ACCOUNT_LOCKOUTS, LOGIN_ATTEMPTS, REGISTRATIONS, TOKEN_REFRESHES
from users.models import CustomerProfile, User, UserRole, normalize_email
from users.tokens import FinflowRefreshToken, RefreshTokenReusedError, issue_token_pair

log = get_logger(__name__)

INVALID_CREDENTIALS_MESSAGE = "Invalid email or password"
USER_FIELDS = ("first_name", "last_name", "phone", "preferred_language")
PROFILE_FIELDS = ("date_of_birth", "address_line", "city", "country")


@dataclass(frozen=True)
class AuthResult:
    user: User
    tokens: dict[str, Any]


class _LoginOutcome(StrEnum):
    SUCCESS = "success"
    INVALID = "invalid_credentials"
    LOCKED = "locked"


class _RefreshOutcome(StrEnum):
    SUCCESS = "success"
    INVALID = "invalid"
    REUSED = "reused"


# ------------------------------------------------------------------------------------------------
# Registration / Kayıt
# ------------------------------------------------------------------------------------------------
def register_customer(data: dict[str, Any], *, ip: str | None) -> AuthResult:
    """Self-registration always yields ``CUSTOMER``. / Kendi kendine kayıt her zaman ``CUSTOMER`` üretir."""
    email = normalize_email(data["email"])
    if User.objects.filter(email=email).exists():
        raise ApiError(ErrorCode.CONFLICT, "An account with this email already exists")
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                email=email,
                password=data["password"],
                first_name=data["first_name"],
                last_name=data["last_name"],
                phone=data.get("phone") or "",
                preferred_language=data.get("preferred_language") or "en",
                role=UserRole.CUSTOMER,  # never taken from the request / asla istekten alınmaz
            )
            CustomerProfile.objects.create(user=user)
            add_to_outbox(new_event(
                "customer.registered",
                CustomerRegistered(customer_id=user.id, role=Role.CUSTOMER, registered_at=user.created_at),
                producer=settings.SERVICE_NAME,
                key=str(user.id),
            ))
            emit_audit(action="auth.register", resource_type="user", resource_id=user.id, actor=user,
                       details={"email": email, "role": user.role}, ip=ip)
            tokens = issue_token_pair(user)
    except IntegrityError as exc:  # concurrent registration with the same e-mail
        raise ApiError(ErrorCode.CONFLICT, "An account with this email already exists") from exc
    REGISTRATIONS.inc()
    log.info("customer_registered", user_id=str(user.id), email=email)
    return AuthResult(user, tokens)


# ------------------------------------------------------------------------------------------------
# Login with lockout / Kilitlemeli giriş
# ------------------------------------------------------------------------------------------------
def login(email: str, password: str, *, ip: str | None) -> AuthResult:
    """Authenticate; after ``LOGIN_MAX_FAILURES`` failures the account is locked for ``LOGIN_LOCKOUT_MINUTES``.

    Güvenlik: bilinmeyen e-posta, yanlış parola ve pasif hesap aynı ``INVALID_CREDENTIALS`` mesajını alır;
    bilinmeyen e-postada da parola özeti hesaplanarak zamanlama farkı giderilir. Kullanıcı satırı
    ``SELECT … FOR UPDATE`` ile kilitlenir, paralel denemeler sayacı atlayamaz.
    """
    email_n = normalize_email(email)
    now = timezone.now()
    tokens: dict[str, Any] | None = None
    locked_until = None
    with transaction.atomic():
        user = User.objects.select_for_update().filter(email=email_n).first()
        if user is None:
            User().set_password(password)  # equalise timing with the known-user path / zamanlama eşitleme
            emit_audit(action="auth.login", resource_type="user", outcome=AuditOutcome.FAILURE,
                       details={"email": email_n, "reason": "UNKNOWN_EMAIL"}, ip=ip)
            outcome = _LoginOutcome.INVALID
        elif user.is_locked(now):
            # No password check while locked (no oracle, no counter growth). / Kilitliyken parola denetlenmez.
            locked_until = user.locked_until
            emit_audit(action="auth.login", resource_type="user", resource_id=user.id,
                       outcome=AuditOutcome.DENIED, details={"reason": "ACCOUNT_LOCKED"}, ip=ip)
            outcome = _LoginOutcome.LOCKED
        else:
            outcome, tokens = _check_password_and_finish(user, password, now, ip)
    LOGIN_ATTEMPTS.labels(outcome.value).inc()
    if outcome is _LoginOutcome.LOCKED:
        raise ApiError(ErrorCode.ACCOUNT_LOCKED, "Account temporarily locked after repeated failed logins",
                       details={"locked_until": locked_until.isoformat() if locked_until else None})
    if outcome is _LoginOutcome.INVALID or tokens is None or user is None:
        raise ApiError(ErrorCode.INVALID_CREDENTIALS, INVALID_CREDENTIALS_MESSAGE)
    log.info("login_succeeded", user_id=str(user.id), role=user.role)
    return AuthResult(user, tokens)


def _check_password_and_finish(user: User, password: str, now: Any,
                               ip: str | None) -> tuple[_LoginOutcome, dict[str, Any] | None]:
    if user.locked_until is not None:  # an expired lock starts a fresh window / süresi dolan kilit sıfırlanır
        user.locked_until = None
        user.failed_login_count = 0
    if not user.check_password(password):
        user.failed_login_count += 1
        just_locked = user.failed_login_count >= settings.LOGIN_MAX_FAILURES
        if just_locked:
            user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
        user.save(update_fields=["failed_login_count", "locked_until", "updated_at"])
        emit_audit(action="auth.login", resource_type="user", resource_id=user.id, outcome=AuditOutcome.FAILURE,
                   details={"reason": "INVALID_PASSWORD", "failed_login_count": user.failed_login_count}, ip=ip)
        if just_locked:
            ACCOUNT_LOCKOUTS.inc()
            emit_audit(action="auth.lockout", resource_type="user", resource_id=user.id,
                       outcome=AuditOutcome.DENIED,
                       details={"failed_login_count": user.failed_login_count,
                                "locked_until": user.locked_until.isoformat() if user.locked_until else None},
                       ip=ip)
        return _LoginOutcome.INVALID, None
    if not user.is_active:
        user.save(update_fields=["failed_login_count", "locked_until", "updated_at"])
        emit_audit(action="auth.login", resource_type="user", resource_id=user.id, outcome=AuditOutcome.DENIED,
                   details={"reason": "ACCOUNT_INACTIVE"}, ip=ip)
        return _LoginOutcome.INVALID, None
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login = now
    user.save(update_fields=["failed_login_count", "locked_until", "last_login", "updated_at"])
    tokens = issue_token_pair(user)
    emit_audit(action="auth.login", resource_type="user", resource_id=user.id, actor=user, ip=ip)
    return _LoginOutcome.SUCCESS, tokens


# ------------------------------------------------------------------------------------------------
# Refresh rotation + logout / Token yenileme ve çıkış
# ------------------------------------------------------------------------------------------------
def _decode_refresh(raw: str) -> FinflowRefreshToken:
    try:
        return FinflowRefreshToken(raw)  # type: ignore[arg-type]
    except RefreshTokenReusedError:
        raise
    except ExpiredTokenError as exc:
        raise ApiError(ErrorCode.TOKEN_EXPIRED, "Refresh token expired") from exc
    except TokenError as exc:
        raise ApiError(ErrorCode.TOKEN_INVALID, "Invalid refresh token") from exc


def _user_id_from_claims(claims: dict[str, Any]) -> uuid.UUID:
    try:
        return uuid.UUID(str(claims.get("sub")))
    except ValueError as exc:
        raise ApiError(ErrorCode.TOKEN_INVALID, "Invalid refresh token") from exc


def revoke_user_refresh_tokens(user_id: uuid.UUID | str) -> int:
    """Blacklist every still-valid refresh token of a user. Call inside a transaction."""
    pending = list(
        OutstandingToken.objects.filter(user_id=user_id, expires_at__gt=timezone.now(),
                                        blacklistedtoken__isnull=True)
    )
    BlacklistedToken.objects.bulk_create([BlacklistedToken(token=t) for t in pending], ignore_conflicts=True)
    return len(pending)


def refresh_tokens(raw: str, *, ip: str | None) -> dict[str, Any]:
    """Rotate: the presented refresh token is blacklisted and a fresh pair is minted from current user state.

    Yenileme: sunulan refresh token kara listeye alınır, kullanıcının güncel durumundan yeni çift üretilir.
    Re-use of an already rotated token is treated as theft: all of the user's refresh tokens are revoked.
    Daha önce kullanılmış bir token yeniden sunulursa hırsızlık kabul edilir ve tüm oturumlar iptal edilir.
    """
    try:
        token = _decode_refresh(raw)
    except RefreshTokenReusedError as exc:
        _handle_reuse(_user_id_from_claims(exc.payload), ip)
        raise ApiError(ErrorCode.TOKEN_INVALID, "Refresh token has already been used") from exc
    user_id = _user_id_from_claims(token.payload)
    tokens: dict[str, Any] | None = None
    with transaction.atomic():
        user = User.objects.filter(pk=user_id).first()
        if user is None or not user.is_active:
            outcome = _RefreshOutcome.INVALID
        elif not token.blacklist_once(user):
            outcome = _RefreshOutcome.REUSED  # lost a concurrent race with the same token
        else:
            tokens = issue_token_pair(user)
            emit_audit(action="auth.refresh", resource_type="user", resource_id=user.id, actor=user, ip=ip)
            outcome = _RefreshOutcome.SUCCESS
    if outcome is _RefreshOutcome.REUSED:
        _handle_reuse(user_id, ip)  # counts the metric / metriği sayar
        raise ApiError(ErrorCode.TOKEN_INVALID, "Refresh token has already been used")
    TOKEN_REFRESHES.labels(outcome.value).inc()
    if tokens is None:
        raise ApiError(ErrorCode.TOKEN_INVALID, "Invalid refresh token")
    return tokens


def _handle_reuse(user_id: uuid.UUID, ip: str | None) -> None:
    TOKEN_REFRESHES.labels(_RefreshOutcome.REUSED.value).inc()
    with transaction.atomic():
        revoked = revoke_user_refresh_tokens(user_id)
        emit_audit(action="auth.refresh", resource_type="user", resource_id=user_id, outcome=AuditOutcome.DENIED,
                   details={"reason": "REFRESH_TOKEN_REUSE", "revoked_tokens": revoked}, ip=ip)
    log.warning("refresh_token_reuse_detected", user_id=str(user_id), revoked=revoked)


def logout(principal: Principal, raw: str, *, ip: str | None) -> None:
    """Blacklist the refresh token (idempotent). Access tokens stay valid until they expire (≤ TTL)."""
    try:
        token = _decode_refresh(raw)
    except RefreshTokenReusedError:
        return  # already revoked / zaten iptal edilmiş
    except ApiError as exc:
        if exc.code == ErrorCode.TOKEN_EXPIRED:
            return  # nothing left to revoke / iptal edilecek bir şey yok
        raise
    if str(token.payload.get("sub")) != str(principal.user_id):
        raise ApiError(ErrorCode.PERMISSION_DENIED, "Refresh token belongs to another user")
    with transaction.atomic():
        user = User.objects.filter(pk=principal.user_id).first()
        token.blacklist_once(user)
        emit_audit(action="auth.logout", resource_type="user", resource_id=principal.user_id, actor=principal,
                   ip=ip)


# ------------------------------------------------------------------------------------------------
# Current user / Mevcut kullanıcı
# ------------------------------------------------------------------------------------------------
def get_active_user(user_id: uuid.UUID) -> User:
    user = User.objects.select_related("profile").filter(pk=user_id).first()
    if user is None or not user.is_active:
        raise ApiError(ErrorCode.TOKEN_INVALID, "User account is not active")
    return user


def update_me(principal: Principal, data: dict[str, Any], *, ip: str | None) -> User:
    with transaction.atomic():
        user = User.objects.select_for_update().filter(pk=principal.user_id, is_active=True).first()
        if user is None:
            raise ApiError(ErrorCode.TOKEN_INVALID, "User account is not active")
        changed: list[str] = []
        for name in USER_FIELDS:
            if name in data and getattr(user, name) != data[name]:
                setattr(user, name, data[name])
                changed.append(name)
        if changed:
            user.save(update_fields=[*changed, "updated_at"])
        profile_data = data.get("profile") or {}
        if profile_data:
            profile, _ = CustomerProfile.objects.get_or_create(user=user)
            profile_changed = [n for n in PROFILE_FIELDS
                               if n in profile_data and getattr(profile, n) != profile_data[n]]
            for name in profile_changed:
                setattr(profile, name, profile_data[name])
            if profile_changed:
                profile.save(update_fields=[*profile_changed, "updated_at"])
                changed += [f"profile.{n}" for n in profile_changed]
        if changed:
            # Only field names are audited, never the (personal) values. / Yalnızca alan adları denetlenir.
            emit_audit(action="user.profile.update", resource_type="user", resource_id=user.id, actor=principal,
                       details={"fields": changed}, ip=ip)
    return get_active_user(principal.user_id)


# ------------------------------------------------------------------------------------------------
# User administration (ADMIN) / Kullanıcı yönetimi
# ------------------------------------------------------------------------------------------------
def create_staff_user(admin: Principal, data: dict[str, Any], *, ip: str | None) -> User:
    email = normalize_email(data["email"])
    if User.objects.filter(email=email).exists():
        raise ApiError(ErrorCode.CONFLICT, "An account with this email already exists")
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                email=email,
                password=data["password"],
                first_name=data["first_name"],
                last_name=data["last_name"],
                phone=data.get("phone") or "",
                preferred_language=data.get("preferred_language") or "en",
                role=data["role"],
            )
            emit_audit(action="user.create", resource_type="user", resource_id=user.id, actor=admin,
                       details={"email": email, "role": user.role}, ip=ip)
    except IntegrityError as exc:
        raise ApiError(ErrorCode.CONFLICT, "An account with this email already exists") from exc
    return user


def update_user(admin: Principal, user_id: uuid.UUID, data: dict[str, Any], *, ip: str | None) -> User:
    """Change role / active flag / unlock. Admins cannot demote or deactivate themselves (lock-out guard)."""
    with transaction.atomic():
        user = User.objects.select_for_update().filter(pk=user_id).first()
        if user is None:
            raise NotFound("User")
        new_role = data.get("role")
        new_active = data.get("is_active")
        if user.id == admin.user_id and (
            (new_role is not None and new_role != UserRole.ADMIN) or new_active is False
        ):
            raise ApiError(ErrorCode.BUSINESS_RULE_VIOLATION,
                           "Administrators cannot remove their own ADMIN role or deactivate themselves")
        changes: dict[str, Any] = {}
        if new_role is not None and new_role != user.role:
            changes["role"] = {"from": user.role, "to": new_role}
            user.role = new_role
        if new_active is not None and new_active != user.is_active:
            changes["is_active"] = {"from": user.is_active, "to": new_active}
            user.is_active = new_active
        if data.get("unlock") and (user.locked_until is not None or user.failed_login_count):
            changes["unlocked"] = True
            user.locked_until = None
            user.failed_login_count = 0
        if changes:
            user.save(update_fields=["role", "is_active", "locked_until", "failed_login_count", "updated_at"])
            if changes.get("is_active", {}).get("to") is False:
                changes["revoked_refresh_tokens"] = revoke_user_refresh_tokens(user.id)
            emit_audit(action="user.update", resource_type="user", resource_id=user.id, actor=admin,
                       details={"changes": changes}, ip=ip)
    return user
