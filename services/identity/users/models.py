"""User and customer profile models (synthetic data only).

Kullanıcı ve müşteri profili modelleri (yalnızca sentetik veri).

* E-mail is the login, stored lower-case and unique case-insensitively (functional unique index).
  E-posta giriş kimliğidir; küçük harfle saklanır, büyük/küçük harf duyarsız benzersizdir.
* Passwords are stored only as Django hashes (PBKDF2 by default). / Parolalar yalnızca özet olarak saklanır.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, ClassVar

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from finflow_common.auth.principal import STAFF_ROLES
from finflow_common.events.schemas import Role

from users.validators import phone_validator


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


class UserRole(models.TextChoices):
    CUSTOMER = Role.CUSTOMER.value, "Customer"
    OPERATOR = Role.OPERATOR.value, "Operator"
    FRAUD_ANALYST = Role.FRAUD_ANALYST.value, "Fraud analyst"
    AUDITOR = Role.AUDITOR.value, "Auditor"
    ADMIN = Role.ADMIN.value, "Admin"


STAFF_ROLE_VALUES = frozenset(r.value for r in STAFF_ROLES)
STAFF_ROLE_CHOICES = [(value, value) for value in sorted(STAFF_ROLE_VALUES)]


class Language(models.TextChoices):
    EN = "en", "English"
    TR = "tr", "Türkçe"


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def create_user(self, email: str, password: str | None = None, **extra: Any) -> User:
        if not email:
            raise ValueError("Users must have an e-mail address")
        user = self.model(email=normalize_email(email), **extra)
        user.set_password(password)  # None → unusable password
        user.save(using=self._db)
        return user

    def get_by_natural_key(self, username: str | None) -> User:
        return self.get(email=normalize_email(username or ""))


class User(AbstractBaseUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254, unique=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    phone = models.CharField(max_length=20, blank=True, default="", validators=[phone_validator])
    preferred_language = models.CharField(max_length=2, choices=Language.choices, default=Language.EN)
    role = models.CharField(max_length=20, choices=UserRole.choices, default=UserRole.CUSTOMER, db_index=True)
    is_active = models.BooleanField(default=True)
    failed_login_count = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects: ClassVar[UserManager] = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = ["first_name", "last_name"]

    class Meta:
        db_table = "users"
        ordering = ("-created_at",)
        constraints: ClassVar[list[Any]] = [
            models.UniqueConstraint(Lower("email"), name="uq_users_email_ci"),
            models.CheckConstraint(condition=Q(role__in=[r.value for r in UserRole]), name="ck_users_role"),
            models.CheckConstraint(condition=Q(preferred_language__in=["en", "tr"]), name="ck_users_language"),
        ]

    def __str__(self) -> str:
        return f"{self.role}:{self.id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)

    @property
    def is_staff_role(self) -> bool:
        return self.role in STAFF_ROLE_VALUES

    def is_locked(self, now: datetime | None = None) -> bool:
        return self.locked_until is not None and self.locked_until > (now or timezone.now())


class KycStatus(models.TextChoices):
    SIMULATED_VERIFIED = "SIMULATED_VERIFIED", "Simulated – verified"


class CustomerProfile(models.Model):
    """Synthetic customer profile; no real KYC is performed. / Sentetik profil; gerçek KYC yapılmaz."""

    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE, related_name="profile")
    date_of_birth = models.DateField(null=True, blank=True)
    address_line = models.CharField(max_length=200, blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    country = models.CharField(max_length=64, blank=True, default="")
    kyc_status = models.CharField(max_length=32, choices=KycStatus.choices, default=KycStatus.SIMULATED_VERIFIED)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "customer_profiles"

    def __str__(self) -> str:
        return f"profile:{self.user_id}"


class ExternalIdentity(models.Model):
    """Links an OIDC subject (provider + ``sub``) to a local user. / OIDC kimliğini yerel kullanıcıya bağlar."""

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="external_identities")
    provider = models.CharField(max_length=100)
    subject = models.CharField(max_length=255)
    email = models.EmailField(max_length=254)
    created_at = models.DateTimeField(default=timezone.now)
    last_login_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "external_identities"
        constraints = [models.UniqueConstraint(fields=["provider", "subject"], name="uq_external_identity")]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.provider}:{self.subject}"


class OidcLoginState(models.Model):
    """One authorization request: single use, short-lived (state, nonce, PKCE verifier stay server-side).

    Tek yetkilendirme isteği: tek kullanımlık, kısa ömürlü (state, nonce, PKCE doğrulayıcısı sunucuda kalır)."""

    state = models.CharField(max_length=64, primary_key=True)
    nonce = models.CharField(max_length=64)
    code_verifier = models.CharField(max_length=128)
    redirect_uri = models.CharField(max_length=500)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "oidc_login_states"

    def __str__(self) -> str:  # pragma: no cover
        return f"oidc-state:{self.state[:8]}"
