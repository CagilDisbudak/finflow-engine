"""Change data capture (Debezium) as an alternative outbox publisher.

Değişiklik verisi yakalama (Debezium) – alternatif outbox yayımlayıcısı.

``OUTBOX_PUBLISHER=cdc`` switches a service from the polling relay to CDC:

* Debezium's PostgreSQL connector reads the INSERTs into ``outbox_messages`` from the WAL (logical replication,
  ``pgoutput``) and its Outbox Event Router writes each row's ``payload`` (the envelope) to the topic named in the
  row's ``topic`` column, keyed by ``message_key``. WAL order is commit order, so per-key order needs no lock.
* The relay no longer publishes; ``run_once()`` becomes a **sweeper**. Each tick records a checkpoint: the
  current WAL position plus the ids of every committed PENDING row (one statement, so every listed row committed
  before that position). Once the connector's replication slot has *confirmed* that position (Debezium confirms
  only after Kafka Connect committed the offsets, i.e. after the broker acknowledged the records), those rows are
  marked ``PUBLISHED``. Outbox stats, the reconciliation backlog check and the admin CLI keep working unchanged.
* A small heartbeat table lets Debezium confirm WAL positions of databases with little outbox traffic.

Not in CDC mode: relay chaos flags (``fail_publish``, ``outbox_delay_ms``, ``duplicate_publish``), Kafka
transactions and the trace / schema-registry headers – the connector writes plain records.

``OUTBOX_PUBLISHER=cdc`` servisi yoklamalı relay'den CDC'ye geçirir: Debezium ``outbox_messages`` INSERT'lerini
WAL'dan okur ve Outbox Event Router her satırı ``topic`` sütunundaki topic'e yazar (WAL sırası = commit sırası).
Relay artık yayımlamaz; ``run_once()`` bir süpürücüye dönüşür: her turda o anki WAL konumu ve commit edilmiş PENDING
satırların kimlikleri kaydedilir; replikasyon slotu o konumu onayladığında satırlar ``PUBLISHED`` olur.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from finflow_common.logging import get_logger

log = get_logger(__name__)

Query = Callable[[str, dict[str, Any]], list[tuple[Any, ...]]]
HEARTBEAT_TABLE = "cdc_heartbeat"


def outbox_publisher() -> str:
    """``relay`` (default) or ``cdc``. / ``relay`` (varsayılan) veya ``cdc``."""
    value = os.getenv("OUTBOX_PUBLISHER", "relay").strip().lower()
    return value if value in {"relay", "cdc"} else "relay"


def _ident(service: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", service.lower()).strip("_")


def slot_name(service: str) -> str:
    """Replication slot / publication name (lowercase letters, digits, underscores)."""
    return f"finflow_{_ident(service)}_outbox"


def connector_name(service: str) -> str:
    return f"finflow-outbox-{_ident(service).replace('_', '-')}"


def parse_lsn(lsn: str) -> int:
    """``'16/B374D848'`` → integer, so WAL positions compare correctly. / LSN'yi karşılaştırılabilir sayıya çevirir."""
    high, low = lsn.split("/")
    return (int(high, 16) << 32) + int(low, 16)


@dataclass
class _Checkpoint:
    lsn: int
    ids: list[int] = field(default_factory=list)


class CdcSweeper:
    """Marks outbox rows PUBLISHED once the connector's replication slot confirmed them.

    Replikasyon slotu onayladığında outbox satırlarını PUBLISHED olarak işaretler."""

    def __init__(self, query: Query, service: str, *, table: str = "outbox_messages", batch: int = 5000,
                 min_interval: float = 1.0) -> None:
        self.query = query
        self.service = service
        self.slot = slot_name(service)
        self.table = table
        self.batch = batch
        self.min_interval = min_interval
        self.checkpoints: deque[_Checkpoint] = deque()
        self._known: set[int] = set()
        # -inf, not 0: monotonic() counts from boot, so on a host up for less than min_interval the first tick would
        # be skipped. / -inf: monotonic() açılıştan sayar; yeni açılmış makinede ilk tur atlanmasın.
        self._last_tick = float("-inf")
        self._warned_at = float("-inf")
        self.last_failed = 0

    def tick(self, force: bool = False) -> int:
        """Confirm older checkpoints, then record a new one. Returns the number of rows marked PUBLISHED."""
        now = time.monotonic()
        if not force and now - self._last_tick < self.min_interval:
            return 0
        self._last_tick = now
        slot = self.query("SELECT confirmed_flush_lsn::text FROM pg_replication_slots WHERE slot_name = %(slot)s",
                          {"slot": self.slot})
        if not slot or not slot[0][0]:
            if now - self._warned_at > 60:
                self._warned_at = now
                log.warning("cdc_slot_missing", service=self.service, slot=self.slot)
            return 0
        confirmed = parse_lsn(slot[0][0])
        ready: list[int] = []
        while self.checkpoints and self.checkpoints[0].lsn <= confirmed:
            ready.extend(self.checkpoints.popleft().ids)
        marked = 0
        if ready:
            rows = self.query(
                f"UPDATE {self.table} SET status = 'PUBLISHED', published_at = now(), last_error = NULL "  # noqa: S608
                "WHERE id = ANY(%(ids)s) AND status = 'PENDING' RETURNING id",
                {"ids": ready},
            )
            marked = len(rows)
            self._known.difference_update(ready)
        # One statement: its snapshot is taken first, so every row it lists committed before the WAL position.
        # Tek ifade: anlık görüntü önce alınır, listelenen her satır o WAL konumundan önce commit edilmiştir.
        [(lsn, ids)] = self.query(
            f"SELECT pg_current_wal_lsn()::text, COALESCE(array_agg(id ORDER BY id), '{{}}') FROM ("  # noqa: S608
            f"  SELECT id FROM {self.table} WHERE status = 'PENDING' AND NOT (id = ANY(%(known)s))"
            "  ORDER BY id LIMIT %(batch)s) AS pending",
            {"known": list(self._known), "batch": self.batch},
        )
        if ids:
            self.checkpoints.append(_Checkpoint(parse_lsn(lsn), list(ids)))
            self._known.update(ids)
        return marked


# --------------------------------------------------------------------------------------- connector config
def connector_config(service: str, database: str, *, host: str = "postgres", port: int = 5432,
                     user: str = "finflow", password: str = "finflow") -> dict[str, str]:
    """Debezium PostgreSQL connector + Outbox Event Router for one service database.

    Bir servis veritabanı için Debezium PostgreSQL bağlayıcısı + Outbox Event Router."""
    prefix = f"cdc.{_ident(service)}"
    return {
        "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
        "plugin.name": "pgoutput",
        "database.hostname": host,
        "database.port": str(port),
        "database.user": user,
        "database.password": password,
        "database.dbname": database,
        "topic.prefix": prefix,
        "slot.name": slot_name(service),
        "publication.name": slot_name(service),
        "publication.autocreate.mode": "filtered",
        "table.include.list": f"public.outbox_messages,public.{HEARTBEAT_TABLE}",
        # Only INSERTs are events; the sweeper's UPDATEs and cleanup DELETEs are skipped.
        # Yalnızca INSERT'ler olaydır; süpürücünün UPDATE'leri ve temizlik DELETE'leri atlanır.
        "skipped.operations": "u,d,t",
        # Handover without a gap: on its first start the connector emits the rows that are still PENDING (taken in
        # the snapshot exported with the slot), then streams every later commit. Rows the relay published meanwhile
        # arrive twice – consumers are idempotent.
        # Boşluksuz devir: ilk açılışta hâlâ PENDING olan satırlar yayımlanır, sonra her commit akıtılır.
        "snapshot.mode": "initial",
        "snapshot.include.collection.list": "public.outbox_messages",
        "snapshot.select.statement.overrides": "public.outbox_messages",
        "snapshot.select.statement.overrides.public.outbox_messages": (
            "SELECT * FROM public.outbox_messages WHERE status = 'PENDING' ORDER BY id"
        ),
        "tombstones.on.delete": "false",
        # A saga is ~10 hops; Debezium's default 500 ms batch wait per hop added ~5 s per transfer (measured).
        # Bir saga ~10 adımdır; adım başına varsayılan 500 ms bekleme transfer başına ~5 sn ekliyordu (ölçüldü).
        "poll.interval.ms": "50",
        "heartbeat.interval.ms": "5000",
        "heartbeat.action.query": (
            f"INSERT INTO {HEARTBEAT_TABLE} (id, ts) VALUES (1, now()) "  # noqa: S608 - constant table name
            "ON CONFLICT (id) DO UPDATE SET ts = now()"
        ),
        "topic.creation.default.replication.factor": "1",
        "topic.creation.default.partitions": "1",
        "key.converter": "org.apache.kafka.connect.storage.StringConverter",
        "value.converter": "org.apache.kafka.connect.storage.StringConverter",
        "transforms": "outbox,dropHeartbeat",
        "transforms.outbox.type": "io.debezium.transforms.outbox.EventRouter",
        "transforms.outbox.predicate": "isOutbox",
        "transforms.outbox.table.field.event.id": "event_id",
        "transforms.outbox.table.field.event.key": "message_key",
        "transforms.outbox.table.field.event.payload": "payload",
        "transforms.outbox.route.by.field": "topic",
        "transforms.outbox.route.topic.replacement": "${routedByValue}",
        "transforms.outbox.table.fields.additional.placement": "event_type:header:event_type",
        "transforms.dropHeartbeat.type": "org.apache.kafka.connect.transforms.Filter",
        "transforms.dropHeartbeat.predicate": "isHeartbeatRow",
        "predicates": "isOutbox,isHeartbeatRow",
        "predicates.isOutbox.type": "org.apache.kafka.connect.transforms.predicates.TopicNameMatches",
        "predicates.isOutbox.pattern": re.escape(f"{prefix}.public.outbox_messages"),
        "predicates.isHeartbeatRow.type": "org.apache.kafka.connect.transforms.predicates.TopicNameMatches",
        "predicates.isHeartbeatRow.pattern": re.escape(f"{prefix}.public.{HEARTBEAT_TABLE}"),
    }


# Service → database (compose / Kubernetes naming). / Servis → veritabanı.
SERVICE_DATABASES = {
    "identity-service": "finflow_identity",
    "account-service": "finflow_account",
    "payment-service": "finflow_payment",
    "orchestrator-service": "finflow_orchestrator",
    "ledger-service": "finflow_ledger",
    "fraud-service": "finflow_fraud",
    "notification-service": "finflow_notification",
    "reporting-service": "finflow_reporting",
}


def _psql(dsn: str) -> Any:
    import psycopg

    return psycopg.connect(dsn, autocommit=True)


def prepare_database(dsn: str) -> None:
    """Heartbeat table (idempotent). / Kalp atışı tablosu."""
    with _psql(dsn) as conn:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {HEARTBEAT_TABLE} (id int PRIMARY KEY, ts timestamptz NOT NULL)")


def drop_slot(dsn: str, service: str) -> bool:
    """Drop the slot + publication (a slot nobody reads keeps WAL forever). / Okunmayan slot WAL'ı tutar."""
    with _psql(dsn) as conn:
        found = conn.execute("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots "
                             "WHERE slot_name = %s AND NOT active", [slot_name(service)]).fetchall()
        conn.execute(f"DROP PUBLICATION IF EXISTS {slot_name(service)}")
        return bool(found)


def main(argv: list[str] | None = None) -> int:
    import httpx

    parser = argparse.ArgumentParser(description="Register / remove the Debezium outbox connectors")
    parser.add_argument("action", choices=["register", "remove"])
    parser.add_argument("--connect", default=os.getenv("CONNECT_URL", "http://connect:8083"))
    parser.add_argument("--pg-host", default=os.getenv("CDC_PG_HOST", "postgres"))
    parser.add_argument("--pg-port", type=int, default=int(os.getenv("CDC_PG_PORT", "5432")))
    parser.add_argument("--pg-user", default=os.getenv("POSTGRES_USER", "finflow"))
    parser.add_argument("--pg-password", default=os.getenv("POSTGRES_PASSWORD", "finflow"))
    parser.add_argument("--retries", type=int, default=60)
    args = parser.parse_args(argv)
    http = httpx.Client(timeout=15)

    def dsn(db: str) -> str:
        return f"postgresql://{args.pg_user}:{args.pg_password}@{args.pg_host}:{args.pg_port}/{db}"

    for attempt in range(args.retries):
        try:
            http.get(f"{args.connect}/connectors").raise_for_status()
            break
        except httpx.HTTPError as exc:
            if attempt == args.retries - 1:
                raise
            print(f"connect not ready ({exc}); retrying", flush=True)
            time.sleep(3)
    for service, db in SERVICE_DATABASES.items():
        name = connector_name(service)
        if args.action == "register":
            prepare_database(dsn(db))
            config = connector_config(service, db, host=args.pg_host, port=args.pg_port, user=args.pg_user,
                                      password=args.pg_password)
            r = http.put(f"{args.connect}/connectors/{name}/config", json=config)
            print(f"{name}: {r.status_code} {r.text[:200] if r.status_code >= 400 else ''}", flush=True)
            r.raise_for_status()
        else:
            # stop → forget the offsets (a re-registered connector snapshots again) → delete → drop the slot
            # durdur → ofsetleri unut (yeniden kaydedilen bağlayıcı tekrar anlık görüntü alır) → sil → slotu düşür
            http.put(f"{args.connect}/connectors/{name}/stop")
            time.sleep(2)
            http.delete(f"{args.connect}/connectors/{name}/offsets")
            http.delete(f"{args.connect}/connectors/{name}")
            time.sleep(1)
            print(f"{name}: removed, slot dropped={drop_slot(dsn(db), service)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
