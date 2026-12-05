from django.apps import AppConfig


class ReportsConfig(AppConfig):
    """Dashboard metrics, reports and CSV/PDF export. / Gösterge metrikleri, raporlar ve dışa aktarma."""

    name = "reports"
    label = "reports"
    verbose_name = "Reports / Raporlar"
    default_auto_field = "django.db.models.BigAutoField"
