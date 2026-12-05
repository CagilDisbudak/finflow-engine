"""Event-log persistence (incl. DLQ messages) and retention.

Olay günlüğü kalıcılığı (DLQ mesajları dahil) ve saklama süresi.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from django.db import connection, models, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import MessageContext
from finflow_common.outbox.django_app.models import ProcessedEvent

from events.models import EventLog

log = get_logger(__name__)

Headers = list[tuple[str, bytes | str | None]]
_MAX_HEADER_LEN = 2000
_MAX_RAW_LEN = 100_000


def decode_headers(headers: Headers | None) -> dict[str, str]:
    """Kafka headers → ``{name: text}`` (last value wins). / Kafka başlıklarını metne çevirir."""
    result: dict[str, str] = {}
    for name, value in headers or []:
        if value is None:
            continue
        text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
        result[str(name)] = text[:_MAX_HEADER_LEN]
    return result


def insert_ignore_conflicts(obj: models.Model, conflict_fields: list[str]) -> bool:
    """``INSERT … ON CONFLICT DO NOTHING RETURNING pk``; True when a row was inserted.

    Yinelenen kayıtta hata üretmeden ``False`` döner (PostgreSQL log gürültüsü yok).
    """
    meta = obj._meta
    qn = connection.ops.quote_name
    fields = [f for f in meta.concrete_fields if not isinstance(f, models.AutoField)]
    params = [f.get_db_prep_save(f.pre_save(obj, add=True), connection) for f in fields]
    columns = ", ".join(qn(f.column) for f in fields)
    placeholders = ", ".join(["%s"] * len(fields))
    conflict = ", ".join(qn(meta.get_field(name).column) for name in conflict_fields)
    sql = (
        f"INSERT INTO {qn(meta.db_table)} ({columns}) VALUES ({placeholders}) "
        f"ON CONFLICT ({conflict}) DO NOTHING RETURNING {qn(meta.pk.column)}"
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
    if row is None:
        return False
    obj.pk = row[0]
    return True


def record_event(env: EventEnvelope, ctx: MessageContext) -> bool:
    """Store a consumed envelope; ``False`` if ``(topic, event_id)`` was already logged (duplicate).

    Tüketilen zarfı kaydeder; ``(topic, event_id)`` zaten varsa ``False`` (tekrar) döner.
    Retried messages are logged under their original topic. / Yeniden denenen mesajlar asıl topic altında.
    """
    obj = EventLog(
        event_id=env.event_id,
        topic=ctx.original_topic or ctx.topic,
        partition=ctx.partition,
        offset=ctx.offset,
        event_type=env.event_type,
        schema_version=env.schema_version,
        key=(env.key or "")[:200],
        correlation_id=(env.correlation_id or "")[:100],
        causation_id=(env.causation_id or None) and env.causation_id[:100],
        producer=(env.producer or "")[:100],
        occurred_at=env.occurred_at,
        payload=env.payload,
        headers=decode_headers(ctx.headers),
        attempt=ctx.attempt or None,
    )
    return insert_ignore_conflicts(obj, ["topic", "event_id"])


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = parse_datetime(str(value))
    except ValueError:
        return None
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def record_dlq_message(topic: str, key: str | None, value: bytes | None, headers: Headers | None,
                       partition: int | None = None, offset: int | None = None) -> bool:
    """Log a dead-lettered message as-is (tolerant parsing, never re-dead-lettered).

    DLQ mesajını olduğu gibi kaydeder (toleranslı ayrıştırma; asla tekrar DLQ'ya gönderilmez, döngü olmaz).
    Keeps ``x-error`` / ``x-original-topic`` / ``x-attempt`` / ``x-consumer-group`` headers.
    """
    hdrs = decode_headers(headers)
    raw = value or b""
    data: dict[str, Any] = {}
    raw_text: str | None = None
    try:
        env = EventEnvelope.from_bytes(raw)
        data = env.model_dump(mode="json")
        occurred = env.occurred_at
    except Exception:  # noqa: BLE001 - invalid envelopes are exactly what DLQs contain
        raw_text = raw.decode("utf-8", "replace")[:_MAX_RAW_LEN]
        try:
            parsed = json.loads(raw)
            data = parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            data = {}
        occurred = _parse_dt(data.get("occurred_at"))
    event_id = _as_uuid(data.get("event_id")) or uuid.uuid5(
        uuid.NAMESPACE_URL, f"finflow-dlq:{topic}:{partition}:{offset}:{hashlib.sha256(raw).hexdigest()}"
    )
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    attempt = _as_int(hdrs["x-attempt"], 0) if "x-attempt" in hdrs else None
    obj = EventLog(
        event_id=event_id,
        topic=topic,
        partition=partition,
        offset=offset,
        event_type=str(data.get("event_type") or hdrs.get("event_type") or "unknown")[:100],
        schema_version=_as_int(data.get("schema_version"), 1),
        key=str(data.get("key") or key or "")[:200],
        correlation_id=str(data.get("correlation_id") or hdrs.get("correlation_id") or "")[:100],
        causation_id=(str(data["causation_id"])[:100] if data.get("causation_id") else None),
        producer=str(data.get("producer") or "")[:100],
        occurred_at=occurred or _parse_dt(hdrs.get("x-failed-at")) or timezone.now(),
        payload=payload,
        headers=hdrs,
        is_dlq=True,
        original_topic=hdrs.get("x-original-topic"),
        error=hdrs.get("x-error"),
        consumer_group=hdrs.get("x-consumer-group") or (topic[4:] if topic.startswith("dlq.") else None),
        attempt=attempt,
        raw_value=raw_text,
    )
    with transaction.atomic():
        return insert_ignore_conflicts(obj, ["topic", "event_id"])


def purge_event_log(retention_days: int, *, now: datetime | None = None, batch_size: int = 10_000) -> int:
    """Delete event-log rows (and inbox rows) older than the retention window, in batches.

    Saklama süresinden eski olay günlüğü (ve inbox) satırlarını gruplar halinde siler.
    Only reporting's own read data – never financial data. / Yalnızca raporlamanın kendi okuma verisi.
    """
    now = now or timezone.now()
    cutoff = now - timedelta(days=retention_days)
    deleted = 0
    while True:
        ids = list(EventLog.objects.filter(occurred_at__lt=cutoff).values_list("id", flat=True)[:batch_size])
        if not ids:
            break
        deleted += EventLog.objects.filter(id__in=ids).delete()[0]
    ProcessedEvent.objects.filter(processed_at__lt=cutoff).delete()
    log.info("event_log_purged", deleted=deleted, cutoff=cutoff.isoformat())
    return deleted
