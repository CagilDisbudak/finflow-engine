"""WSGI entry point (gunicorn). / WSGI giriş noktası (gunicorn)."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "reporting_service.settings")

from finflow_common.tracing import configure_tracing, instrument_django  # noqa: E402

configure_tracing(os.getenv("SERVICE_NAME", "reporting-service"))
instrument_django()

application = get_wsgi_application()
