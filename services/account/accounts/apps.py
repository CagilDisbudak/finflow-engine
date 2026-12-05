"""Django app configuration. / Django uygulama yapılandırması."""

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"
    label = "accounts"
    verbose_name = "Accounts / Hesaplar"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Registers the OpenAPI extension for the JWT authentication class.
        from accounts.api import schema  # noqa: F401
