"""Reconciliation API (docs/api.md §8). / Mutabakat API'si.

Read: OPERATOR, AUDITOR, ADMIN · run + review: ADMIN (ARCHITECTURE §10.3).
"""

from __future__ import annotations

import django_filters
from django.db.models import Q, QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from finflow_common.drf_support import HasRole, principal_of
from finflow_common.events.schemas import Role

from reconciliation.api.serializers import (
    DiscrepancyReviewSerializer,
    DiscrepancySerializer,
    ReconciliationReportDetailSerializer,
    ReconciliationReportSerializer,
)
from reconciliation.clients import ServiceClients, default_clients
from reconciliation.models import Discrepancy, ReconciliationReport
from reconciliation.services import ReconciliationService, review_discrepancy
from reporting_service.api_utils import RECONCILIATION_READ_ROLES
from reporting_service.filters import DateRangeFilterSet


def get_reconciliation_clients() -> ServiceClients:
    """Indirection point so tests can inject fake clients. / Testlerin sahte istemci enjekte etmesi için."""
    return default_clients()


class ReconciliationReportFilter(DateRangeFilterSet):
    date_field = "started_at"
    status = django_filters.ChoiceFilter(choices=ReconciliationReport.Status.choices)
    trigger = django_filters.ChoiceFilter(choices=ReconciliationReport.Trigger.choices)

    class Meta:
        model = ReconciliationReport
        fields: list[str] = []


class DiscrepancyFilter(DateRangeFilterSet):
    status = django_filters.ChoiceFilter(choices=Discrepancy.Status.choices)
    severity = django_filters.ChoiceFilter(choices=Discrepancy.Severity.choices)
    check = django_filters.CharFilter(field_name="check_name")
    report_id = django_filters.UUIDFilter(field_name="report_id")
    resource_type = django_filters.CharFilter(field_name="resource_type")
    resource_id = django_filters.CharFilter(field_name="resource_id")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = Discrepancy
        fields: list[str] = []

    def filter_search(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        return queryset.filter(Q(message__icontains=value) | Q(resource_id__icontains=value)
                               | Q(notes__icontains=value))


class ReconciliationReportListView(generics.ListAPIView):
    permission_classes = [HasRole(*RECONCILIATION_READ_ROLES)]
    serializer_class = ReconciliationReportSerializer
    queryset = ReconciliationReport.objects.all().order_by("-started_at")
    filterset_class = ReconciliationReportFilter


class ReconciliationReportDetailView(generics.RetrieveAPIView):
    permission_classes = [HasRole(*RECONCILIATION_READ_ROLES)]
    serializer_class = ReconciliationReportDetailSerializer
    queryset = ReconciliationReport.objects.prefetch_related("discrepancies")
    lookup_field = "id"
    lookup_url_kwarg = "report_id"


class ReconciliationRunView(APIView):
    permission_classes = [HasRole(Role.ADMIN)]

    @extend_schema(request=None, responses={201: ReconciliationReportDetailSerializer},
                   summary="Run reconciliation synchronously / Mutabakatı eşzamanlı çalıştır")
    def post(self, request: Request) -> Response:
        report = ReconciliationService(get_reconciliation_clients()).run(
            trigger=ReconciliationReport.Trigger.MANUAL, principal=principal_of(request)
        )
        report = ReconciliationReport.objects.prefetch_related("discrepancies").get(pk=report.pk)
        return Response(ReconciliationReportDetailSerializer(report).data, status=status.HTTP_201_CREATED)


class DiscrepancyListView(generics.ListAPIView):
    permission_classes = [HasRole(*RECONCILIATION_READ_ROLES)]
    serializer_class = DiscrepancySerializer
    queryset = Discrepancy.objects.all().order_by("-created_at", "id")
    filterset_class = DiscrepancyFilter


class DiscrepancyDetailView(generics.RetrieveAPIView):
    permission_classes = [HasRole(*RECONCILIATION_READ_ROLES)]
    serializer_class = DiscrepancySerializer
    queryset = Discrepancy.objects.all()
    lookup_field = "id"
    lookup_url_kwarg = "discrepancy_id"


class DiscrepancyReviewView(APIView):
    permission_classes = [HasRole(Role.ADMIN)]

    @extend_schema(request=DiscrepancyReviewSerializer, responses={200: DiscrepancySerializer},
                   summary="Review a discrepancy / Uyumsuzluğu incele")
    def post(self, request: Request, discrepancy_id) -> Response:  # noqa: ANN001
        body = DiscrepancyReviewSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = review_discrepancy(discrepancy_id, status=body.validated_data["status"],
                               notes=body.validated_data["notes"], principal=principal_of(request))
        return Response(DiscrepancySerializer(d).data)
