"""Internal service-to-service API (``/internal/v1``, ``X-Internal-Token``, never routed by the gateway).

Servisler arası iç API (``X-Internal-Token`` gerekir, gateway üzerinden yönlendirilmez). Used by reporting
(reconciliation) and payment (account directory). / Mutabakat ve ödeme servisleri tarafından kullanılır.
"""

from __future__ import annotations

from django.conf import settings
from django.db.models import QuerySet
from django.utils import timezone
from finflow_common.drf_support import InternalTokenPermission, StandardPagination, parse_uuid
from finflow_common.errors import NotFound
from finflow_common.outbox.django_app.services import outbox_stats
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.account_numbers import normalize
from accounts.api.serializers import (
    ExpiredReservationSerializer,
    InternalAccountSerializer,
    InternalBalanceSerializer,
)
from accounts.models import Account, FundsReservation


class InternalPagination(StandardPagination):
    max_page_size = 1000


class InternalView(APIView):
    authentication_classes: list = []
    permission_classes = [InternalTokenPermission]


class BalancesView(InternalView, GenericAPIView):
    """All operational balances, paginated (reconciliation). / Tüm operasyonel bakiyeler (mutabakat)."""

    serializer_class = InternalBalanceSerializer
    pagination_class = InternalPagination

    def get_queryset(self) -> QuerySet[Account]:
        return Account.objects.order_by("created_at", "id")

    def get(self, request: Request) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(InternalBalanceSerializer(page, many=True).data)


class AccountDetailView(InternalView):
    def get(self, request: Request, account_id: str) -> Response:
        account = Account.objects.filter(pk=parse_uuid(account_id)).first()
        if account is None:
            raise NotFound("Account")
        return Response(InternalAccountSerializer(account).data)


class AccountByNumberView(InternalView):
    def get(self, request: Request, account_number: str) -> Response:
        account = Account.objects.filter(account_number=normalize(account_number)).first()
        if account is None:
            raise NotFound("Account")
        return Response(InternalAccountSerializer(account).data)


class ExpiredReservationsView(InternalView):
    """Reservations still RESERVED after ``expires_at`` – reported, never auto-released.

    Süresi dolduğu halde RESERVED olan rezervasyonlar – yalnızca raporlanır, otomatik serbest bırakılmaz.
    """

    def get(self, request: Request) -> Response:
        rows = (
            FundsReservation.objects.filter(status=FundsReservation.Status.RESERVED, expires_at__lt=timezone.now())
            .order_by("expires_at", "id")[: settings.EXPIRED_RESERVATIONS_MAX]
        )
        return Response({"items": ExpiredReservationSerializer(rows, many=True).data})


class OutboxStatsView(InternalView):
    def get(self, request: Request) -> Response:
        return Response(outbox_stats(settings.SERVICE_NAME))
