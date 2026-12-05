"""Platform key/value settings managed by administrators.

Yöneticiler tarafından yönetilen platform anahtar/değer ayarları.
"""

from __future__ import annotations

from django.core.validators import RegexValidator
from django.db import models

SETTING_KEY_PATTERN = r"^[a-z0-9][a-z0-9_.\-]{0,99}$"
setting_key_validator = RegexValidator(
    regex=SETTING_KEY_PATTERN,
    message="Key must be 1-100 chars: lower-case letters, digits, '_', '.', '-'",
    code="invalid_key",
)


class AdminSetting(models.Model):
    key = models.CharField(primary_key=True, max_length=100, validators=[setting_key_validator])
    value = models.JSONField()
    description = models.CharField(max_length=500, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "admin_settings"
        ordering = ("key",)

    def __str__(self) -> str:
        return self.key
