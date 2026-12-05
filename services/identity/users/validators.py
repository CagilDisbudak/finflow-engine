"""Password policy (docs/api.md §1) and input validators.

Parola politikası (docs/api.md §1) ve girdi doğrulayıcıları.

Policy / Politika: ≥ 10 characters, at least one upper-case letter, one lower-case letter, one digit and one
symbol; at most 128 characters (bounds hashing cost). Messages never echo the password.
"""

from __future__ import annotations

import re
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128

phone_validator = RegexValidator(
    regex=r"^\+?[1-9]\d{6,14}$",
    message="Phone must be in international format, e.g. +905551112233",
    code="invalid_phone",
)


class PasswordPolicyValidator:
    """Django ``AUTH_PASSWORD_VALIDATORS`` entry enforcing the FinFlow policy."""

    def validate(self, password: str, user: Any | None = None) -> None:
        errors: list[ValidationError] = []
        if len(password) < PASSWORD_MIN_LENGTH:
            errors.append(ValidationError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.",
                                          code="password_too_short"))
        if len(password) > PASSWORD_MAX_LENGTH:
            errors.append(ValidationError(f"Password must be at most {PASSWORD_MAX_LENGTH} characters long.",
                                          code="password_too_long"))
        if not re.search(r"[A-Z]", password):
            errors.append(ValidationError("Password must contain an upper-case letter.", code="password_no_upper"))
        if not re.search(r"[a-z]", password):
            errors.append(ValidationError("Password must contain a lower-case letter.", code="password_no_lower"))
        if not re.search(r"\d", password):
            errors.append(ValidationError("Password must contain a digit.", code="password_no_digit"))
        if not re.search(r"[^A-Za-z0-9]", password) or password.isspace():
            errors.append(ValidationError("Password must contain a symbol.", code="password_no_symbol"))
        if errors:
            raise ValidationError(errors)

    def get_help_text(self) -> str:
        return (f"Your password must be {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters and contain upper- "
                "and lower-case letters, a digit and a symbol.")
