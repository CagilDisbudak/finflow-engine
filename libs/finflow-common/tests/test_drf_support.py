"""DRF integration with a minimal Django configuration. / Minimal Django yapılandırmasıyla DRF entegrasyonu."""

import uuid

import django
from django.conf import settings

from finflow_common.auth.testing import generate_test_keypair, make_token

_, PUBLIC = generate_test_keypair()
if not settings.configured:
    settings.configure(
        DEBUG=True, SECRET_KEY="test", ROOT_URLCONF=__name__, ALLOWED_HOSTS=["*"],
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "rest_framework"],
        MIDDLEWARE=["finflow_common.drf_support.CorrelationIdMiddleware"],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
        REST_FRAMEWORK={
            "DEFAULT_AUTHENTICATION_CLASSES": ["finflow_common.drf_support.JWTPrincipalAuthentication"],
            "DEFAULT_PERMISSION_CLASSES": ["finflow_common.drf_support.IsAuthenticatedPrincipal"],
            "EXCEPTION_HANDLER": "finflow_common.drf_support.finflow_exception_handler",
            "UNAUTHENTICATED_USER": None,
        },
        FINFLOW_JWT_PUBLIC_KEY=PUBLIC, FINFLOW_JWKS_URL=None, FINFLOW_INTERNAL_API_TOKEN="secret",
        FINFLOW_SERVICE_NAME="drf-test",
    )
    django.setup()

from django.urls import path  # noqa: E402
from rest_framework import serializers  # noqa: E402
from rest_framework.response import Response  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402
from rest_framework.views import APIView  # noqa: E402

from finflow_common.drf_support import HasRole, InternalTokenPermission, principal_of  # noqa: E402
from finflow_common.errors import ApiError, ErrorCode  # noqa: E402
from finflow_common.events.schemas import Role  # noqa: E402


class MeView(APIView):
    def get(self, request):
        p = principal_of(request)
        return Response({"id": str(p.user_id), "role": p.role})


class AdminView(APIView):
    permission_classes = [HasRole(Role.ADMIN)]

    def get(self, request):
        return Response({"ok": True})


class AmountSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)


class ValidateView(APIView):
    def post(self, request):
        AmountSerializer(data=request.data).is_valid(raise_exception=True)
        raise ApiError(ErrorCode.CURRENCY_MISMATCH, "Currency mismatch")


class InternalView(APIView):
    authentication_classes: list = []
    permission_classes = [InternalTokenPermission]

    def get(self, request):
        return Response({"ok": True})


urlpatterns = [path("me", MeView.as_view()), path("admin", AdminView.as_view()),
               path("validate", ValidateView.as_view()), path("internal", InternalView.as_view())]


def test_drf_auth_roles_errors_and_correlation():
    c = APIClient()
    r = c.get("/me")
    assert r.status_code in (401, 403) and r.json()["error"]["code"] in ("AUTHENTICATION_REQUIRED", "PERMISSION_DENIED")
    uid = uuid.uuid4()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(uid)}", HTTP_X_CORRELATION_ID="corr-drf-0001")
    r = c.get("/me")
    assert r.json() == {"id": str(uid), "role": "CUSTOMER"} and r["X-Correlation-ID"] == "corr-drf-0001"
    assert c.get("/admin").json()["error"]["code"] == "PERMISSION_DENIED"
    bad = c.post("/validate", {"amount": "abc"}, format="json")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    biz = c.post("/validate", {"amount": "1.00"}, format="json")
    assert biz.status_code == 422 and biz.json()["error"]["code"] == "CURRENCY_MISMATCH"
    c.credentials(HTTP_AUTHORIZATION="Bearer not-a-jwt")
    assert c.get("/me").json()["error"]["code"] == "TOKEN_INVALID"


def test_internal_token_permission():
    c = APIClient()
    assert c.get("/internal").status_code == 403
    assert c.get("/internal", HTTP_X_INTERNAL_TOKEN="secret").status_code == 200
