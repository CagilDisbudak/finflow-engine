"""Users app configuration. / Kullanıcılar uygulaması yapılandırması."""

from __future__ import annotations

from django.apps import AppConfig


class UsersConfig(AppConfig):
    name = "users"
    label = "users"
    verbose_name = "Users / Kullanıcılar"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Register the OpenAPI security scheme for finflow_common's authentication class.
        from users import schema  # noqa: F401
        from users.keys import install_verifier_key

        # Verify incoming tokens with this service's own public key (no self-HTTP JWKS fetch).
        # Gelen token'lar servisin kendi açık anahtarıyla doğrulanır.
        install_verifier_key()
