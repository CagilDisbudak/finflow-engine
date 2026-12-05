"""Audit app configuration. / Denetim uygulaması yapılandırması."""

from __future__ import annotations

from django.apps import AppConfig


class AuditConfig(AppConfig):
    name = "audit"
    label = "audit"
    verbose_name = "Audit log / Denetim kaydı"
    default_auto_field = "django.db.models.BigAutoField"
