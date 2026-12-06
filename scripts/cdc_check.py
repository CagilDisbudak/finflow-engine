"""Verify CDC publishing against the running stack (`make cdc-up`).

Çalışan sisteme karşı CDC yayınını doğrular (`make cdc-up`).

1. every outbox connector and its task is RUNNING / her bağlayıcı ve görevi çalışıyor
2. every replication slot exists and is active, and its lag is small / her slot var, aktif ve gecikmesi küçük
3. a transfer completes although no relay publishes / hiçbir relay yayımlamadığı hâlde transfer tamamlanır
4. its Kafka record came from Debezium (Outbox Event Router `id` header, no relay trace header)
5. the sweeper marks the rows PUBLISHED; no outbox is left with old PENDING rows
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

import httpx
import psycopg

sys.path.insert(0, str(Path(__file__).parent))
from e2e_check import account, deposit, register, wait
from finflow_common.outbox.cdc import SERVICE_DATABASES, connector_name, slot_name

CONNECT = os.getenv("CONNECT_URL", "http://localhost:18083")
PG = os.getenv("CDC_CHECK_PG", "postgresql://finflow:finflow@localhost:15432/{db}")
KAFKA = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:19094")
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}", flush=True)
    return ok


def sql(db: str, query: str, params: list | None = None) -> list[tuple]:
    with psycopg.connect(PG.format(db=db), autocommit=True) as conn:
        return conn.execute(query, params or []).fetchall()


def record_for(topic: str, payment_id: str, timeout: float = 30) -> tuple[dict[str, bytes], bytes] | None:
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer({"bootstrap.servers": KAFKA, "group.id": f"cdc-check-{uuid.uuid4().hex[:8]}",
                  "enable.auto.commit": False})
    try:
        meta = c.list_topics(topic, timeout=10).topics[topic]
        parts = []
        for p in meta.partitions:
            _low, high = c.get_watermark_offsets(TopicPartition(topic, p), timeout=10)
            parts.append(TopicPartition(topic, p, max(high - 200, 0)))
        c.assign(parts)
        deadline = time.time() + timeout
        while time.time() < deadline:
            m = c.poll(1.0)
            if m is None or m.error():
                continue
            if payment_id.encode() in (m.value() or b""):
                return {k: v for k, v in (m.headers() or [])}, m.value()
        return None
    finally:
        c.close()


def main() -> int:
    http = httpx.Client(timeout=10)
    # 1 – connectors
    for service in SERVICE_DATABASES:
        name = connector_name(service)
        r = http.get(f"{CONNECT}/connectors/{name}/status")
        status = r.json() if r.status_code == 200 else {}
        tasks = [t.get("state") for t in status.get("tasks", [])]
        check(f"connector {name} running", status.get("connector", {}).get("state") == "RUNNING"
              and tasks == ["RUNNING"], f"{status.get('connector', {}).get('state')} {tasks}")
    # 2 – slots
    for service, db in SERVICE_DATABASES.items():
        rows = sql(db, "SELECT active, pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn)::bigint "
                       "FROM pg_replication_slots WHERE slot_name = %s", [slot_name(service)])
        ok = bool(rows) and rows[0][0] and rows[0][1] < 64 * 1024 * 1024
        check(f"slot {slot_name(service)} active, lag < 64 MB", ok, f"{rows[0][1]:,} bytes" if rows else "missing")
    # 3 – a transfer through Debezium only
    a, _ = register()
    b, _ = register()
    acc_a, acc_b = account(a)["id"], account(b)["id"]
    time.sleep(2)
    deposit(a, acc_a, "100.00")
    r = a.post("/payments/transfers", {"source_account_id": acc_a, "destination_account_id": acc_b,
                                        "amount": "25.00", "currency": "USD", "description": "cdc check"},
               uuid.uuid4().hex)
    pid = r.json()["id"]
    final = wait(a, pid, timeout=90).get("status")
    check("transfer completes with Debezium publishing every event", final == "COMPLETED", str(final))
    # 4 – the record came from the connector
    found = record_for("payment.requested", pid)
    headers = found[0] if found else {}
    check("payment.requested written by the Outbox Event Router", bool(found) and "id" in headers
          and "traceparent" not in headers, f"headers={sorted(headers)}")
    # 5 – sweeper
    deadline = time.time() + 30
    while time.time() < deadline:
        pending = sql("finflow_payment", "SELECT count(*) FROM outbox_messages WHERE status = 'PENDING' "
                                         "AND payload->'payload'->>'payment_id' = %s", [pid])[0][0]
        if pending == 0:
            break
        time.sleep(1)
    check("sweeper marked the payment's outbox rows PUBLISHED", pending == 0, f"{pending} pending")
    stale = {db: sql(db, "SELECT count(*) FROM outbox_messages WHERE status = 'PENDING' "
                         "AND created_at < now() - interval '30 seconds'")[0][0] for db in SERVICE_DATABASES.values()}
    check("no outbox has PENDING rows older than 30 s", not any(stale.values()), str(stale))
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} CDC checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
