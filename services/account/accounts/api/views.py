"""Public account API (``/api/v1/accounts``) – thin views over ``accounts.services``.

Genel hesap API'si – ``accounts.services`` üzerinde ince view katmanı.

Authorization / Yetkilendirme (ARCHITECTURE §10.3):
* list / detail / balance / transactions: owner (customer) or any staff role; other customers get 404;
* create, lookup: CUSTOMER; freeze / unfreeze: OPERATOR, ADMIN; close: owner, OPERATOR, ADMIN.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema
from finflow_common.drf_support import HasRole, IsAuthenticatedPrincipal, parse_uuid, principal_of
from finflow_common.events.schemas import Role
from rest_framework import mixins, status, viewsets
from rest_framework import serializers as drf_serializers
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.api.filters import AccountFilter, MovementFilter
from accounts.api.serializers import (
    AccountCreateSerializer,
    AccountSerializer,
    BalanceSerializer,
    LookupQuerySerializer,
    LookupSerializer,
    MovementSerializer,
    StatusChangeSerializer,
)
from accounts.models import Account, BalanceMovement
from accounts.services import lifecycle

UUID_REGEX = r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}"


def client_ip(request: Request) -> str | None:
    """Caller IP for the audit trail (first ``X-Forwarded-For`` hop set by the gateway)."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or None
    return request.META.get("REMOTE_ADDR")


MOVEMENT_PARAMETERS = [
    OpenApiParameter("date_from", str, description="ISO-8601 lower bound (inclusive)"),
    OpenApiParameter("date_to", str, description="ISO-8601 upper bound (inclusive)"),
    OpenApiParameter("movement_type", str, enum=BalanceMovement.Type.values),
    OpenApiParameter("payment_id", str),
    OpenApiParameter("operation_id", str),
    OpenApiParameter("page", int),
    OpenApiParameter("page_size", int),
]


class AccountViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = AccountSerializer
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = AccountFilter
    ordering_fields = ["created_at", "updated_at", "available_balance", "currency", "account_type", "status"]
    ordering = ["created_at", "id"]
    lookup_value_regex = UUID_REGEX
    queryset = Account.objects.none()  # schema generation only; real queryset is per principal

    def get_permissions(self) -> list[Any]:
        if self.action in {"create", "lookup"}:
            classes = [HasRole(Role.CUSTOMER)]
        elif self.action in {"freeze", "unfreeze"}:
            classes = [HasRole(Role.OPERATOR, Role.ADMIN)]
        elif self.action == "close":
            classes = [HasRole(Role.CUSTOMER, Role.OPERATOR, Role.ADMIN)]
        else:
            classes = [IsAuthenticatedPrincipal]
        return [cls() for cls in classes]

    def get_queryset(self) -> Any:
        if getattr(self, "swagger_fake_view", False):
            return Account.objects.none()
        return lifecycle.visible_accounts(principal_of(self.request))

    def get_object(self) -> Account:
        return lifecycle.get_visible_account(principal_of(self.request), parse_uuid(self.kwargs["pk"]))

    @extend_schema(request=AccountCreateSerializer, responses={201: AccountSerializer})
    def create(self, request: Request) -> Response:
        data = AccountCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        account = lifecycle.create_account(principal_of(request), ip=client_ip(request), **data.validated_data)
        return Response(AccountSerializer(account).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses=BalanceSerializer)
    @action(detail=False, methods=["get"], filter_backends=[], pagination_class=None)
    def tenants(self, request: Request) -> Response:
        """Legal entities accounts can be opened in (ADR-0015). / Hesap açılabilecek grup şirketleri."""
        from django.conf import settings

        return Response({"items": settings.TENANTS, "default": settings.TENANTS[0]})

    @action(detail=True, methods=["get"], filter_backends=[], pagination_class=None)
    def balance(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        return Response(BalanceSerializer(account, context={"as_of": timezone.now()}).data)

    @extend_schema(parameters=MOVEMENT_PARAMETERS, responses=MovementSerializer(many=True))
    @action(detail=True, methods=["get"], filter_backends=[])
    def transactions(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        movements = MovementFilter(request.query_params, queryset=BalanceMovement.objects.filter(account=account))
        if not movements.is_valid():
            raise drf_serializers.ValidationError(movements.errors)
        page = self.paginate_queryset(movements.qs.order_by("-created_at", "-id"))
        return self.get_paginated_response(MovementSerializer(page, many=True).data)

    def _change_status(self, request: Request, pk: str | None, action_name: str) -> Response:
        body = StatusChangeSerializer(data=request.data or {})
        body.is_valid(raise_exception=True)
        account = lifecycle.change_status(principal_of(request), parse_uuid(pk or ""), action_name,
                                          reason=body.validated_data.get("reason"), ip=client_ip(request))
        return Response(AccountSerializer(account).data)

    @extend_schema(request=StatusChangeSerializer, responses=AccountSerializer)
    @action(detail=True, methods=["post"], filter_backends=[], pagination_class=None)
    def freeze(self, request: Request, pk: str | None = None) -> Response:
        return self._change_status(request, pk, "freeze")

    @extend_schema(request=StatusChangeSerializer, responses=AccountSerializer)
    @action(detail=True, methods=["post"], filter_backends=[], pagination_class=None)
    def unfreeze(self, request: Request, pk: str | None = None) -> Response:
        return self._change_status(request, pk, "unfreeze")

    @extend_schema(request=StatusChangeSerializer, responses=AccountSerializer)
    @action(detail=True, methods=["post"], filter_backends=[], pagination_class=None)
    def close(self, request: Request, pk: str | None = None) -> Response:
        return self._change_status(request, pk, "close")

    @extend_schema(parameters=[OpenApiParameter("account_number", str, required=True)],
                   responses=LookupSerializer)
    @action(detail=False, methods=["get"], url_path="lookup", filter_backends=[], pagination_class=None)
    def lookup(self, request: Request) -> Response:
        query = LookupQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        account = lifecycle.lookup_by_number(query.validated_data["account_number"])
        return Response(LookupSerializer(account).data)
