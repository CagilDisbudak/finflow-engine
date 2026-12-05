from django.apps import AppConfig


class ProjectionsConfig(AppConfig):
    """Kafka read models (eventually consistent). / Kafka okuma modelleri (nihai tutarlı)."""

    name = "projections"
    label = "projections"
    verbose_name = "Read-model projections / Okuma modeli projeksiyonları"
    default_auto_field = "django.db.models.BigAutoField"
