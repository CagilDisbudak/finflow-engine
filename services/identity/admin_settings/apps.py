"""Admin settings app configuration. / Yönetici ayarları uygulaması yapılandırması."""

from __future__ import annotations

from django.apps import AppConfig


class AdminSettingsConfig(AppConfig):
    name = "admin_settings"
    label = "admin_settings"
    verbose_name = "Admin settings / Yönetici ayarları"
    default_auto_field = "django.db.models.BigAutoField"
