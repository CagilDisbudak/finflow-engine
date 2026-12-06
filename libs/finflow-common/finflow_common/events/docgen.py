"""Render the event catalog to Markdown (``python -m finflow_common.events.docgen > docs/events.md``).

Olay kataloğunu Markdown'a dönüştürür.
"""

from __future__ import annotations

import json

from finflow_common.events.catalog import CONSUMER_GROUPS, EVENT_TYPES, TOPICS, dlq_topic, retry_topic


def render() -> str:
    out: list[str] = [
        "# Kafka Event Contracts / Kafka Olay Sözleşmeleri",
        "",
        "> Generated from `finflow_common/events/catalog.py` and `schemas.py` – do not edit by hand.",
        "> `finflow_common/events` kodundan üretilmiştir – elle düzenlemeyin.",
        "",
        "## Envelope / Zarf",
        "",
        "| Field | Type | Description | Açıklama |",
        "|---|---|---|---|",
        "| `event_id` | UUID | Unique message id (dedupe key) | Benzersiz mesaj kimliği (tekilleştirme) |",
        "| `event_type` | string | Catalog type, e.g. `funds.reserved` | Katalog tipi |",
        "| `schema_version` | int | Payload schema version | İçerik şema sürümü |",
        "| `occurred_at` | ISO-8601 UTC | Creation time | Oluşturulma zamanı |",
        "| `correlation_id` | string | Business flow id | İş akışı kimliği |",
        "| `causation_id` | string? | Id of the causing message | Sebep olan mesajın kimliği |",
        "| `producer` | string | Producing service | Üreten servis |",
        "| `key` | string | Partition key | Bölümleme anahtarı |",
        "| `payload` | object | Type-specific body | Tipe özel içerik |",
        "",
        "## Headers / Başlıklar",
        "",
        "| Header | Description | Açıklama |",
        "|---|---|---|",
        "| `event_type`, `schema_version`, `correlation_id`, `event_id` | Envelope metadata (routing without parsing) "
        "| Zarf meta verisi (ayrıştırmadan yönlendirme) |",
        "| `traceparent` | W3C trace context | W3C iz bağlamı |",
        "| `schema_subject`, `schema_id` | Registry subject and id of the message's JSON Schema "
        "| Mesajın JSON Schema'sının kayıt subject'i ve kimliği |",
        "| `x-original-topic`, `x-attempt`, `x-error`, … | Retry/DLQ bookkeeping | Retry/DLQ bilgileri |",
        "",
        "## Delivery and contracts / Teslimat ve sözleşmeler",
        "",
        "* Outbox relays publish each batch in **one Kafka transaction**; consumers read `read_committed`, so a batch "
        "is visible completely or not at all. Moving a failed message to its retry/DLQ topic and committing its "
        "offset is one transaction too (read-process-write). See ADR-0009.",
        "* Every event type is registered in the **schema registry** (Karapace, Confluent API, "
        "`http://localhost:18081`) as subject `finflow.<event_type>.v<schema_version>` with "
        "`BACKWARD_TRANSITIVE` compatibility; snapshots live in `contracts/schemas/` (`make schemas`).",
        "* Relay partileri **tek Kafka transaction'ında** yayımlanır; tüketiciler `read_committed` okur. Başarısız "
        "mesajın retry/DLQ'ya taşınması ve ofsetinin commit'i de tek transaction'dır. Her olay tipi şema kaydında "
        "`finflow.<olay>.v<sürüm>` subject'iyle `BACKWARD_TRANSITIVE` uyumlulukla kayıtlıdır.",
        "",
        "## Topics / Topic'ler",
        "",
        "| Topic | Partitions | Key | Description | Açıklama |",
        "|---|---|---|---|---|",
    ]
    for t in sorted(TOPICS.values(), key=lambda t: t.name):
        out.append(f"| `{t.name}` | {t.partitions} | `{t.key}` | {t.description} | {t.description_tr} |")
    out += ["", "Retry / DLQ topics per consumer group / Tüketici grubu başına retry ve DLQ topic'leri:", ""]
    for g in CONSUMER_GROUPS.values():
        out.append(f"* `{g}` → `{retry_topic(g)}`, `{dlq_topic(g)}`")
    out += ["", "## Event types / Olay tipleri", ""]
    for spec in sorted(EVENT_TYPES.values(), key=lambda e: (e.kind, e.event_type)):
        schema = spec.model.model_json_schema()
        out += [
            f"### `{spec.event_type}` (v{spec.version}, {spec.kind})",
            "",
            f"* Topic: `{spec.topic}` · Producer: `{spec.producer}` · "
            f"Registry subject: `finflow.{spec.event_type}.v{spec.version}`",
            f"* EN: {spec.description}",
            f"* TR: {spec.description_tr}",
            "",
            "| Field | Type | Required |",
            "|---|---|---|",
        ]
        required = set(schema.get("required", []))
        for name, prop in schema.get("properties", {}).items():
            typ = (
                prop.get("type")
                or prop.get("$ref", "").split("/")[-1]
                or " | ".join(str(a.get("type") or a.get("$ref", "").split("/")[-1]) for a in prop.get("anyOf", []))
            )
            fmt = prop.get("format")
            out.append(f"| `{name}` | {typ}{f' ({fmt})' if fmt else ''} | {'yes' if name in required else 'no'} |")
        out += [
            "",
            "<details><summary>JSON Schema</summary>",
            "",
            "```json",
            json.dumps(schema, indent=2, ensure_ascii=False),
            "```",
            "",
            "</details>",
            "",
        ]
    return "\n".join(out)


if __name__ == "__main__":  # pragma: no cover
    print(render())
