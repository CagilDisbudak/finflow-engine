"""WSGI entry point (gunicorn). / WSGI giriş noktası (gunicorn).

Fails fast when no JWT signing key is available. / İmzalama anahtarı yoksa hemen başarısız olur.
"""

from __future__ import annotations

import os

from django.core.wsgi import get_wsgi_application
from finflow_common.tracing import configure_tracing, instrument_django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "identity_service.settings")

# Tracing must be installed before the handler loads its middleware. / İzleme, ara katmanlardan önce kurulur.
configure_tracing(os.getenv("SERVICE_NAME", "identity-service"))
instrument_django()

application = get_wsgi_application()

from users.keys import get_key_material, install_verifier_key  # noqa: E402

get_key_material()  # raises ImproperlyConfigured when no key can be loaded/generated
install_verifier_key()
