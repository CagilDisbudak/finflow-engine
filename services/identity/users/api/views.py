"""Auth, profile and user-administration endpoints (thin views; logic lives in ``users.services``).

Kimlik doğrulama, profil ve kullanıcı yönetimi uç noktaları (ince görünümler; mantık ``users.services`` içinde).
"""

from __future__ import annotations

import uuid
from typing import Any

import django_filters
from drf_spectacular.utils import OpenApiResponse, extend_schema
from finflow_common.drf_support import HasRole, IsAuthenticatedPrincipal, principal_of
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role
from rest_framework import generics, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from identity_service.request_meta import client_ip
from identity_service.throttling import AuthScopedRateThrottle
from users import oidc, services
from users.api.serializers import (
    AdminUserSerializer,
    AuthResponseSerializer,
    LoginSerializer,
    MeSerializer,
    MeUpdateSerializer,
    RefreshResponseSerializer,
    RefreshSerializer,
    RegisterSerializer,
    StaffCreateSerializer,
    UserAdminUpdateSerializer,
    UserSerializer,
)
from users.models import User, UserRole
from users.permissions import CurrentRoleConfirmed

ADMIN_PERMISSIONS = [IsAuthenticatedPrincipal, HasRole(Role.ADMIN), CurrentRoleConfirmed]


def _auth_payload(result: services.AuthResult) -> dict[str, Any]:
    return {"user": UserSerializer(result.user).data, "tokens": result.tokens}


class PublicAuthView(APIView):
    """Public endpoint: no bearer authentication, per-IP throttling. / Herkese açık uç nokta."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]
    throttle_classes = [AuthScopedRateThrottle]


class RegisterView(PublicAuthView):
    throttle_scope = "auth_register"

    @extend_schema(request=RegisterSerializer, responses={201: AuthResponseSerializer}, tags=["auth"])
    def post(self, request: Request) -> Response:
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = services.register_customer(serializer.validated_data, ip=client_ip(request))
        return Response(_auth_payload(result), status=status.HTTP_201_CREATED)


class LoginView(PublicAuthView):
    throttle_scope = "auth_login"

    @extend_schema(request=LoginSerializer, responses={200: AuthResponseSerializer}, tags=["auth"])
    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        result = services.login(data["email"], data["password"], ip=client_ip(request))
        return Response(_auth_payload(result))


class RefreshView(PublicAuthView):
    throttle_scope = "auth_refresh"

    @extend_schema(request=RefreshSerializer, responses={200: RefreshResponseSerializer}, tags=["auth"])
    def post(self, request: Request) -> Response:
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tokens = services.refresh_tokens(serializer.validated_data["refresh"], ip=client_ip(request))
        return Response({"tokens": tokens})


class LogoutView(APIView):
    @extend_schema(request=RefreshSerializer, responses={204: OpenApiResponse(description="Logged out")},
                   tags=["auth"])
    def post(self, request: Request) -> Response:
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.logout(principal_of(request), serializer.validated_data["refresh"], ip=client_ip(request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    @extend_schema(responses={200: MeSerializer}, tags=["auth"])
    def get(self, request: Request) -> Response:
        user = services.get_active_user(principal_of(request).user_id)
        return Response(MeSerializer(user).data)

    @extend_schema(request=MeUpdateSerializer, responses={200: MeSerializer}, tags=["auth"])
    def patch(self, request: Request) -> Response:
        serializer = MeUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = services.update_me(principal_of(request), serializer.validated_data, ip=client_ip(request))
        return Response(MeSerializer(user).data)


class UserFilter(django_filters.FilterSet):
    role = django_filters.ChoiceFilter(choices=UserRole.choices)
    is_active = django_filters.BooleanFilter()
    date_from = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    date_to = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="lte")

    class Meta:
        model = User
        fields = ("role", "is_active", "date_from", "date_to")


class UserListCreateView(generics.ListAPIView):
    permission_classes = ADMIN_PERMISSIONS
    serializer_class = AdminUserSerializer
    queryset = User.objects.all()
    filterset_class = UserFilter
    search_fields = ("email", "first_name", "last_name")
    ordering_fields = ("created_at", "email", "role", "last_login")
    ordering = ("-created_at", "id")

    @extend_schema(tags=["users"])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(request=StaffCreateSerializer, responses={201: AdminUserSerializer}, tags=["users"])
    def post(self, request: Request) -> Response:
        serializer = StaffCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.create_staff_user(principal_of(request), serializer.validated_data, ip=client_ip(request))
        return Response(AdminUserSerializer(user).data, status=status.HTTP_201_CREATED)


class UserDetailView(APIView):
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(responses={200: AdminUserSerializer}, tags=["users"])
    def get(self, request: Request, user_id: uuid.UUID) -> Response:
        user = generics.get_object_or_404(User, pk=user_id)
        return Response(AdminUserSerializer(user).data)

    @extend_schema(request=UserAdminUpdateSerializer, responses={200: AdminUserSerializer}, tags=["users"])
    def patch(self, request: Request, user_id: uuid.UUID) -> Response:
        serializer = UserAdminUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.update_user(principal_of(request), user_id, serializer.validated_data,
                                    ip=client_ip(request))
        return Response(AdminUserSerializer(user).data)


# ------------------------------------------------------------------------------------------------
# OIDC single sign-on (ADR-0012) / OIDC tek oturum açma
# ------------------------------------------------------------------------------------------------
class OidcConfigView(PublicAuthView):
    throttle_scope = "auth_refresh"

    @extend_schema(responses={200: OpenApiResponse(description='{"enabled": bool, "provider": str}')}, tags=["auth"])
    def get(self, request: Request) -> Response:
        return Response(oidc.public_config())


class OidcStartView(PublicAuthView):
    throttle_scope = "auth_login"

    @extend_schema(responses={200: OpenApiResponse(description='{"authorization_url": str, "state": str}')},
                   tags=["auth"])
    def post(self, request: Request) -> Response:
        redirect_uri = str(request.data.get("redirect_uri") or "")
        return Response(oidc.start(redirect_uri))


class OidcCallbackView(PublicAuthView):
    throttle_scope = "auth_login"

    @extend_schema(responses={200: AuthResponseSerializer}, tags=["auth"])
    def post(self, request: Request) -> Response:
        code, state = str(request.data.get("code") or ""), str(request.data.get("state") or "")
        if not code or not state:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "code and state are required")
        result = oidc.complete(code, state, ip=client_ip(request))
        return Response({"user": UserSerializer(result.user).data, "tokens": result.tokens,
                         "new_user": result.created})

