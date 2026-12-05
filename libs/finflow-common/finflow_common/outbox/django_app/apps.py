from django.apps import AppConfig


class FinflowOutboxConfig(AppConfig):
    name = "finflow_common.outbox.django_app"
    label = "finflow_outbox"
    verbose_name = "FinFlow outbox / inbox"
    default_auto_field = "django.db.models.BigAutoField"
