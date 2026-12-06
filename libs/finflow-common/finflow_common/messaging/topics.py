"""Topic administration and consumer-lag inspection.

Topic yönetimi ve tüketici gecikmesi (lag) ölçümü.
Usage / Kullanım: ``python -m finflow_common.messaging.topics --bootstrap kafka:9092 --replication 1``
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

from finflow_common.events.catalog import CONSUMER_GROUPS, TOPICS, all_topic_names

DLQ_RETENTION_MS = 14 * 24 * 3600 * 1000


def topic_specs() -> list[dict[str, Any]]:
    """Every catalog topic with partitions and config – used by ``ensure_topics`` and the Helm chart (Strimzi
    ``KafkaTopic`` resources). / Her katalog topic'i: hem ``ensure_topics`` hem Helm chart'ı (Strimzi) kullanır."""
    return [
        {
            "name": name,
            "partitions": TOPICS[name].partitions if name in TOPICS else 3,
            "config": {"retention.ms": str(DLQ_RETENTION_MS)} if name.startswith("dlq.") else {},
        }
        for name in all_topic_names(include_retry=True)
    ]


def ensure_topics(bootstrap: str, replication: int = 1, partitions: int | None = None, retries: int = 30) -> list[str]:
    """Create every catalog topic (idempotent). Returns the topics that were created."""
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": bootstrap})
    for attempt in range(retries):
        try:
            existing = set(admin.list_topics(timeout=5).topics)
            break
        except Exception:
            time.sleep(min(2 * (attempt + 1), 10))
    else:
        raise RuntimeError("Kafka not reachable")
    new = [
        NewTopic(spec["name"], num_partitions=partitions or spec["partitions"], replication_factor=replication,
                 config=spec["config"])
        for spec in topic_specs()
        if spec["name"] not in existing
    ]
    created: list[str] = []
    if new:
        for name, fut in admin.create_topics(new).items():
            try:
                fut.result()
                created.append(name)
            except Exception as exc:
                if "TOPIC_ALREADY_EXISTS" not in str(exc):
                    raise
    return created


def consumer_lag(bootstrap: str, groups: list[str] | None = None, timeout: float = 5.0) -> list[dict[str, Any]]:
    """Return per group/topic lag = Σ(high watermark − committed offset)."""
    from confluent_kafka import Consumer, ConsumerGroupTopicPartitions, TopicPartition
    from confluent_kafka.admin import AdminClient

    admin = AdminClient({"bootstrap.servers": bootstrap})
    probe = Consumer({"bootstrap.servers": bootstrap, "group.id": "finflow-lag-probe", "enable.auto.commit": False})
    rows: list[dict[str, Any]] = []
    try:
        for group in groups or list(CONSUMER_GROUPS.values()):
            try:
                fut = admin.list_consumer_group_offsets([ConsumerGroupTopicPartitions(group)])[group]
                offsets = fut.result(timeout=timeout).topic_partitions or []
            except Exception:
                continue
            per_topic: dict[str, dict[str, int]] = {}
            for tp in offsets:
                if tp.offset < 0:
                    continue
                _low, high = probe.get_watermark_offsets(TopicPartition(tp.topic, tp.partition), timeout=timeout)
                agg = per_topic.setdefault(tp.topic, {"lag": 0, "partitions": 0})
                agg["lag"] += max(high - tp.offset, 0)
                agg["partitions"] += 1
            for topic, agg in sorted(per_topic.items()):
                rows.append({"group": group, "topic": topic, "lag": agg["lag"], "partitions": agg["partitions"]})
    finally:
        probe.close()
    return rows


def main() -> None:  # pragma: no cover - CLI
    parser = argparse.ArgumentParser(description="Create FinFlow Kafka topics")
    parser.add_argument("--bootstrap", default="localhost:19094")
    parser.add_argument("--replication", type=int, default=1)
    parser.add_argument("--json", action="store_true", help="print the topic specs (Helm chart) and exit")
    args = parser.parse_args()
    if args.json:
        print(json.dumps(topic_specs(), indent=2))
        return
    created = ensure_topics(args.bootstrap, args.replication)
    print(f"created {len(created)} topics: {', '.join(created) or '-'}")


if __name__ == "__main__":  # pragma: no cover
    main()
