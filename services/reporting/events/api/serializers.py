"""Event explorer serializers. / Olay gezgini serileştiricileri."""

from __future__ import annotations

from rest_framework import serializers

from events.models import EventLog


class EventLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventLog
        fields = ["event_id", "event_type", "schema_version", "topic", "partition", "offset", "key",
                  "correlation_id", "causation_id", "producer", "occurred_at", "received_at", "payload",
                  "is_dlq", "original_topic", "error", "consumer_group", "attempt"]
        read_only_fields = fields


class EventOccurrenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventLog
        fields = ["topic", "partition", "offset", "is_dlq", "original_topic", "error", "received_at"]
        read_only_fields = fields


class EventDetailSerializer(EventLogSerializer):
    envelope = serializers.SerializerMethodField()
    kafka = serializers.SerializerMethodField()
    headers = serializers.JSONField(read_only=True)
    raw_value = serializers.CharField(read_only=True, allow_null=True)
    occurrences = serializers.SerializerMethodField()

    class Meta(EventLogSerializer.Meta):
        fields = [*EventLogSerializer.Meta.fields, "envelope", "kafka", "headers", "raw_value", "occurrences"]
        read_only_fields = fields

    def get_envelope(self, obj: EventLog) -> dict:
        return obj.envelope()

    def get_kafka(self, obj: EventLog) -> dict:
        return {"topic": obj.topic, "partition": obj.partition, "offset": obj.offset}

    def get_occurrences(self, obj: EventLog) -> list[dict]:
        rows = EventLog.objects.filter(event_id=obj.event_id).order_by("is_dlq", "received_at")
        return EventOccurrenceSerializer(rows, many=True).data


class TopicStatSerializer(serializers.Serializer):
    topic = serializers.CharField()
    count = serializers.IntegerField()
    last_event_at = serializers.DateTimeField(allow_null=True)
    is_dlq = serializers.BooleanField()


class TopicStatsResponseSerializer(serializers.Serializer):
    items = TopicStatSerializer(many=True)
