from django.apps import AppConfig


class EventsConfig(AppConfig):
    """Kafka event log + explorer + worker. / Kafka olay günlüğü, gezgin ve işçi."""

    name = "events"
    label = "events"
    verbose_name = "Kafka event log / Kafka olay günlüğü"
    default_auto_field = "django.db.models.BigAutoField"
