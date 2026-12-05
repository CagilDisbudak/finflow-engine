"""Request/response serializers for auth, profile and user administration.

Kimlik doğrulama, profil ve kullanıcı yönetimi için istek/yanıt serileştiricileri.
Password fields are write-only, never trimmed and never echoed in errors. / Parolalar asla geri döndürülmez.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from users.models import STAFF_ROLE_CHOICES, CustomerProfile, Language, User, UserRole, normalize_email
from users.validators import PASSWORD_MAX_LENGTH, phone_validator


def _check_password_policy(password: str, *, email: str, first_name: str = "", last_name: str = "") -> None:
    probe = User(email=normalize_email(email), first_name=first_name, last_name=last_name)
    try:
        validate_password(password, user=probe)
    except DjangoValidationError as exc:
        raise serializers.ValidationError({"password": list(exc.messages)}) from exc


class PasswordField(serializers.CharField):
    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("write_only", True)
        kwargs.setdefault("trim_whitespace", False)
        kwargs.setdefault("max_length", PASSWORD_MAX_LENGTH)
        kwargs.setdefault("style", {"input_type": "password"})
        super().__init__(**kwargs)


# ------------------------------------------------------------------------------------------------
# Output / Çıktı
# ------------------------------------------------------------------------------------------------
class ProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerProfile
        fields = ("date_of_birth", "address_line", "city", "country", "kyc_status")
        read_only_fields = fields


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("id", "email", "first_name", "last_name", "phone", "role", "preferred_language", "is_active",
                  "created_at")
        read_only_fields = fields


class MeSerializer(UserSerializer):
    profile = serializers.SerializerMethodField()

    class Meta(UserSerializer.Meta):
        fields = (*UserSerializer.Meta.fields, "last_login", "profile")
        read_only_fields = fields

    @extend_schema_field(ProfileSerializer(allow_null=True))
    def get_profile(self, obj: User) -> dict[str, Any] | None:
        try:
            profile = obj.profile
        except CustomerProfile.DoesNotExist:
            return None
        return ProfileSerializer(profile).data


class AdminUserSerializer(UserSerializer):
    class Meta(UserSerializer.Meta):
        fields = (*UserSerializer.Meta.fields, "failed_login_count", "locked_until", "last_login", "updated_at")
        read_only_fields = fields


class TokensSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    token_type = serializers.CharField(default="Bearer")
    expires_in = serializers.IntegerField(help_text="Access token lifetime in seconds")


class AuthResponseSerializer(serializers.Serializer):
    user = UserSerializer()
    tokens = TokensSerializer()


class RefreshResponseSerializer(serializers.Serializer):
    tokens = TokensSerializer()


# ------------------------------------------------------------------------------------------------
# Input / Girdi
# ------------------------------------------------------------------------------------------------
class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = PasswordField()
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True, validators=[phone_validator])
    preferred_language = serializers.ChoiceField(choices=Language.choices, required=False, default=Language.EN)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _check_password_policy(attrs["password"], email=attrs["email"], first_name=attrs["first_name"],
                               last_name=attrs["last_name"])
        return attrs


class LoginSerializer(serializers.Serializer):
    # Plain CharField (not EmailField): malformed e-mails get the same INVALID_CREDENTIALS answer.
    email = serializers.CharField(max_length=254)
    password = PasswordField(max_length=256)


class RefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField(max_length=4096)


class ProfileUpdateSerializer(serializers.Serializer):
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    address_line = serializers.CharField(max_length=200, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    country = serializers.CharField(max_length=64, required=False, allow_blank=True)

    def validate_date_of_birth(self, value: dt.date | None) -> dt.date | None:
        if value is not None and not (dt.date(1900, 1, 1) <= value <= dt.date.today()):
            raise serializers.ValidationError("Date of birth must be between 1900-01-01 and today.")
        return value


class MeUpdateSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=100, required=False)
    last_name = serializers.CharField(max_length=100, required=False)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True, validators=[phone_validator])
    preferred_language = serializers.ChoiceField(choices=Language.choices, required=False)
    profile = ProfileUpdateSerializer(required=False)


class StaffCreateSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = PasswordField()
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    role = serializers.ChoiceField(choices=STAFF_ROLE_CHOICES)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True, validators=[phone_validator])
    preferred_language = serializers.ChoiceField(choices=Language.choices, required=False, default=Language.EN)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _check_password_policy(attrs["password"], email=attrs["email"], first_name=attrs["first_name"],
                               last_name=attrs["last_name"])
        return attrs


class UserAdminUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=UserRole.choices, required=False)
    is_active = serializers.BooleanField(required=False)
    unlock = serializers.BooleanField(required=False, help_text="Reset failed-login counter and lock")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs:
            raise serializers.ValidationError("Provide at least one of: role, is_active, unlock.")
        return attrs
