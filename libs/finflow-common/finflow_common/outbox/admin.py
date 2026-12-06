"""Operator CLI for outbox rows that could not be published (works for every service's ``outbox_messages``).

Yayımlanamayan outbox satırları için operatör aracı (tüm servislerin ``outbox_messages`` tablosunda çalışır).

A row becomes ``FAILED`` after ``max_attempts`` publish attempts (e.g. during a long broker outage). Two decisions:

* ``requeue`` – the event is still needed: move it back to ``PENDING`` (consumers are idempotent, so a late
  delivery is harmless when the effect has not happened yet).
* ``discard`` – the event is **superseded** (e.g. the saga already finished through resent commands, which carry
  new event ids): mark it ``DISCARDED`` with a reason. Re-publishing it would deliver stale commands.

Every command is a **dry run** unless ``--apply`` is given, and only touches rows that are ``FAILED``::

    docker compose exec orchestrator-worker python -m finflow_common.outbox.admin list
    docker compose exec orchestrator-worker python -m finflow_common.outbox.admin discard \
        --reason "superseded by saga resends after Kafka outage" --apply

The database comes from ``--dsn`` or ``DATABASE_URL``. Her komut ``--apply`` verilmedikçe yalnızca önizlemedir.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from finflow_common.logging import get_logger

log = get_logger(__name__)


def _engine(dsn: str) -> Engine:
    if dsn.startswith("postgresql://") or dsn.startswith("postgres://"):
        dsn = "postgresql+psycopg://" + dsn.split("://", 1)[1]
    return create_engine(dsn)


def list_failed(engine: Engine, ids: list[int] | None = None) -> list[dict[str, Any]]:
    sql = ("SELECT id, event_type, message_key, attempts, created_at, left(coalesce(last_error, ''), 120) AS error "
           "FROM outbox_messages WHERE status = 'FAILED'" + (" AND id = ANY(:ids)" if ids else "") + " ORDER BY id")
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql), {"ids": ids} if ids else {})]


def discard_failed(engine: Engine, reason: str, *, ids: list[int] | None = None, apply: bool = False) -> list[int]:
    """Mark FAILED rows as DISCARDED with ``reason``; returns the affected ids. / FAILED → DISCARDED."""
    if not reason.strip():
        raise ValueError("a reason is required / gerekçe zorunludur")
    rows = [r["id"] for r in list_failed(engine, ids)]
    if apply and rows:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE outbox_messages SET status = 'DISCARDED', "
                     "last_error = 'discarded by operator: ' || :reason "
                     "|| ' | last error: ' || coalesce(last_error, '') "
                     "WHERE status = 'FAILED' AND id = ANY(:ids)"),
                {"reason": reason.strip()[:300], "ids": rows},
            )
        log.warning("outbox_rows_discarded", count=len(rows), ids=rows, reason=reason)
    return rows


def requeue_failed_rows(engine: Engine, *, ids: list[int] | None = None, apply: bool = False) -> list[int]:
    """Move FAILED rows back to PENDING (published again by the relay). / FAILED → PENDING."""
    rows = [r["id"] for r in list_failed(engine, ids)]
    if apply and rows:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE outbox_messages SET status = 'PENDING', attempts = 0, available_at = now() "
                     "WHERE status = 'FAILED' AND id = ANY(:ids)"),
                {"ids": rows},
            )
        log.warning("outbox_rows_requeued", count=len(rows), ids=rows)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finflow_common.outbox.admin", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["list", "requeue", "discard"])
    ap.add_argument("--dsn", default=os.getenv("DATABASE_URL"))
    ap.add_argument("--ids", help="comma-separated outbox ids (default: every FAILED row)")
    ap.add_argument("--reason", default="", help="required for discard")
    ap.add_argument("--apply", action="store_true", help="perform the change (otherwise dry run)")
    args = ap.parse_args(argv)
    if not args.dsn:
        ap.error("--dsn or DATABASE_URL is required")
    engine = _engine(args.dsn)
    ids = [int(x) for x in args.ids.split(",")] if args.ids else None
    rows = list_failed(engine, ids)
    for r in rows:
        print(f"{r['id']:>10}  {r['event_type']:<28} key={r['message_key']}  attempts={r['attempts']}  {r['error']}")
    print(f"{len(rows)} FAILED row(s)")
    if args.command == "list" or not rows:
        return 0
    if args.command == "discard":
        if not args.reason.strip():
            ap.error("--reason is required for discard / discard için --reason zorunlu")
        done = discard_failed(engine, args.reason, ids=ids, apply=args.apply)
    else:
        done = requeue_failed_rows(engine, ids=ids, apply=args.apply)
    verb = {"discard": "discarded", "requeue": "requeued"}[args.command]
    print(f"{len(done)} row(s) {verb}" if args.apply else f"dry run: {len(done)} row(s) would be {verb} (add --apply)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
