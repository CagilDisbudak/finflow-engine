"""WSGI entry point (gunicorn). / WSGI giriş noktası (gunicorn)."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "account_service.settings")

from finflow_common.logging import configure_logging  # noqa: E402
from finflow_common.tracing import configure_tracing, instrument_django  # noqa: E402

_service = os.getenv("SERVICE_NAME", "account-service")
configure_logging(_service)
configure_tracing(_service)
instrument_django()

application = get_wsgi_application()
