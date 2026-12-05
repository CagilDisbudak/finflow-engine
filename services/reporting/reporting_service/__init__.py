"""FinFlow Reporting & Reconciliation service (Django project). / Raporlama ve Mutabakat servisi.

Educational simulation only – never processes real money.
Yalnızca eğitim amaçlı simülasyondur – gerçek para işlemez.
"""

from reporting_service.celery_app import app as celery_app

__all__ = ["celery_app"]
