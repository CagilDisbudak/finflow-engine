from django.apps import AppConfig


class ReconciliationConfig(AppConfig):
    """Reconciliation checks, reports and discrepancy review. / Mutabakat kontrolleri ve raporları."""

    name = "reconciliation"
    label = "reconciliation"
    verbose_name = "Reconciliation / Mutabakat"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from reconciliation.metrics import register_collector

        register_collector()
