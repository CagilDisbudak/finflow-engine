"""Versioned event envelope used for every Kafka message. / Her Kafka mesajı için sürümlü olay zarfı."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from finflow_common.context import causation_id_var, get_correlation_id


def utcnow() -> datetime:
    return datetime.now(UTC)


class EventEnvelope(BaseModel):
    """Common metadata wrapper. / Ortak meta veri sarmalayıcısı.

    * ``event_id`` – unique id, used for consumer de-duplication (inbox) / tekilleştirme için benzersiz kimlik
    * ``correlation_id`` – ties together every message of one business flow / iş akışını bağlar
    * ``causation_id`` – the event/command that directly caused this one / bu olaya doğrudan sebep olan mesaj
    * ``key`` – Kafka partition key (e.g. payment_id) / bölümleme anahtarı
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    event_type: str
    schema_version: int = 1
    occurred_at: datetime = Field(default_factory=utcnow)
    correlation_id: str
    causation_id: str | None = None
    producer: str
    key: str
    payload: dict[str, Any]

    def to_json(self) -> str:
        return self.model_dump_json()

    def to_bytes(self) -> bytes:
        return self.to_json().encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes | str) -> EventEnvelope:
        return cls.model_validate(json.loads(data))

    def kafka_headers(self) -> list[tuple[str, bytes]]:
        return [
            ("event_type", self.event_type.encode()),
            ("schema_version", str(self.schema_version).encode()),
            ("correlation_id", self.correlation_id.encode()),
            ("event_id", str(self.event_id).encode()),
        ]


def new_event(
    event_type: str,
    payload: BaseModel | dict[str, Any],
    *,
    producer: str,
    key: str,
    correlation_id: str | None = None,
    causation_id: str | uuid.UUID | None = None,
    schema_version: int | None = None,
    event_id: uuid.UUID | None = None,
) -> EventEnvelope:
    """Build an envelope, validating the payload against the catalog schema.

    Zarfı oluşturur ve içeriği katalogdaki şemaya göre doğrular.
    """
    from finflow_common.events.catalog import EVENT_TYPES  # local import avoids cycles

    spec = EVENT_TYPES.get(event_type)
    version = schema_version or (spec.version if spec else 1)
    if isinstance(payload, BaseModel):
        data = payload.model_dump(mode="json")
    else:
        data = payload
    if spec is not None:
        data = spec.model.model_validate(data).model_dump(mode="json")
    cause = causation_id if causation_id is not None else causation_id_var.get()
    return EventEnvelope(
        event_id=event_id or uuid.uuid4(),
        event_type=event_type,
        schema_version=version,
        correlation_id=correlation_id or get_correlation_id(),
        causation_id=str(cause) if cause else None,
        producer=producer,
        key=str(key),
        payload=data,
    )
