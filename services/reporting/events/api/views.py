"""Kafka event explorer (OPERATOR, AUDITOR, ADMIN). / Kafka olay gezgini."""

from __future__ import annotations

import django_filters
from django.db.models import Count, Max, Q, QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework import generics
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from finflow_common.drf_support import HasRole
from finflow_common.errors import NotFound

from events.api.serializers import EventDetailSerializer, EventLogSerializer, TopicStatsResponseSerializer
from events.consumers import subscribed_topics
from events.models import EventLog
from reporting_service.api_utils import EVENT_EXPLORER_ROLES, try_uuid
from reporting_service.filters import DateRangeFilterSet


class EventLogFilter(DateRangeFilterSet):
    date_field = "occurred_at"
    topic = django_filters.CharFilter(field_name="topic")
    event_type = django_filters.CharFilter(field_name="event_type")
    correlation_id = django_filters.CharFilter(field_name="correlation_id")
    key = django_filters.CharFilter(field_name="key")
    producer = django_filters.CharFilter(field_name="producer")
    is_dlq = django_filters.BooleanFilter(field_name="is_dlq")
    original_topic = django_filters.CharFilter(field_name="original_topic")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = EventLog
        fields: list[str] = []

    def filter_search(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        value = value.strip()
        q = (Q(key__icontains=value) | Q(correlation_id__icontains=value) | Q(event_type__icontains=value)
             | Q(causation_id__icontains=value) | Q(payload__icontains=value) | Q(error__icontains=value))
        uid = try_uuid(value)
        if uid is not None:
            q |= Q(event_id=uid)
        return queryset.filter(q)


class EventListView(generics.ListAPIView):
    permission_classes = [HasRole(*EVENT_EXPLORER_ROLES)]
    serializer_class = EventLogSerializer
    queryset = EventLog.objects.all().order_by("-occurred_at", "-id")
    filterset_class = EventLogFilter


class EventDetailView(APIView):
    permission_classes = [HasRole(*EVENT_EXPLORER_ROLES)]

    @extend_schema(responses={200: EventDetailSerializer}, summary="Event envelope + Kafka coordinates")
    def get(self, request: Request, event_id) -> Response:  # noqa: ANN001
        # Prefer the original (non-DLQ) copy; all copies are listed in ``occurrences``.
        row = EventLog.objects.filter(event_id=event_id).order_by("is_dlq", "received_at").first()
        if row is None:
            raise NotFound("Event")
        return Response(EventDetailSerializer(row).data)


class EventTopicsView(APIView):
    permission_classes = [HasRole(*EVENT_EXPLORER_ROLES)]

    @extend_schema(responses={200: TopicStatsResponseSerializer}, summary="Event counts per topic")
    def get(self, request: Request) -> Response:
        stats = {
            r["topic"]: r
            for r in EventLog.objects.values("topic").annotate(count=Count("id"), last_event_at=Max("occurred_at"))
        }
        names = sorted(set(subscribed_topics()) | set(stats))
        items = [
            {
                "topic": name,
                "count": stats.get(name, {}).get("count", 0),
                "last_event_at": stats.get(name, {}).get("last_event_at"),
                "is_dlq": name.startswith("dlq."),
            }
            for name in names
        ]
        return Response(TopicStatsResponseSerializer({"items": items}).data)
