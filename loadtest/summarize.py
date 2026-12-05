"""Summarize Locust CSVs + monitor samples + payment DB into a Markdown table.

Locust CSV'lerini, izleyici örneklerini ve ödeme veritabanını Markdown tablosuna özetler.
    .venv/bin/python loadtest/summarize.py 100 500 1000 > loadtest/results/summary.md
"""

from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

import psycopg

RAW = Path(__file__).parent / "results" / "raw"
DSN = "postgresql://finflow:finflow@localhost:15432/finflow_payment"


def locust(u: str) -> dict[str, dict[str, str]]:
    with open(RAW / f"u{u}_stats.csv") as fh:
        return {r["Name"]: r for r in csv.DictReader(fh)}


def monitor(u: str) -> tuple[int, int, int]:
    with open(RAW / f"monitor-u{u}.csv") as fh:
        rows = list(csv.reader(fh))[1:]
    conns = [int(r[1]) for r in rows if r[1].isdigit()]
    lags = [int(r[3]) for r in rows if r[3].lstrip("-").isdigit()]
    return max(conns, default=0), round(sum(conns) / max(len(conns), 1)), max(lags, default=0)


def payments(u: str) -> dict[str, float]:
    start = datetime.fromisoformat((RAW / f"u{u}.start").read_text().strip())
    end = datetime.fromisoformat((RAW / f"u{u}.end").read_text().strip())
    secs = (end - start).total_seconds()
    with psycopg.connect(DSN) as c:
        created, completed, p50, p95 = c.execute(
            """SELECT count(*), count(*) FILTER (WHERE completed_at < %s),
                      percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM completed_at - created_at))
                        FILTER (WHERE completed_at IS NOT NULL AND payment_type <> 'DEPOSIT'),
                      percentile_cont(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM completed_at - created_at))
                        FILTER (WHERE completed_at IS NOT NULL AND payment_type <> 'DEPOSIT')
               FROM payments WHERE created_at >= %s AND created_at < %s""",
            (end, start, end),
        ).fetchone()
    return {
        "secs": secs,
        "created": created,
        "completed": completed,
        "tps": completed / secs,
        "saga_p50_ms": (p50 or 0) * 1000,
        "saga_p95_ms": (p95 or 0) * 1000,
    }


def main(users: list[str]) -> None:
    print(
        "| Users | Duration | Requests | Error rate | Req/s | Avg | P95 | P99 | Payments accepted/s | Completed TPS | "
        "Saga p50 / p95 | DB conn max (avg) | Max Kafka lag |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for u in users:
        agg = locust(u)["Aggregated"]
        mx, avg, lag = monitor(u)
        p = payments(u)
        n, f = int(agg["Request Count"]), int(agg["Failure Count"])
        print(
            f"| {u} | {p['secs'] / 60:.0f} min | {n:,} | {100 * f / max(n, 1):.2f} % | "
            f"{float(agg['Requests/s']):.1f} | "
            f"{float(agg['Average Response Time']):.0f} ms | {agg['95%']} ms | {agg['99%']} ms | "
            f"{p['created'] / p['secs']:.1f} | {p['tps']:.2f} | "
            f"{p['saga_p50_ms'] / 1000:.1f} s / {p['saga_p95_ms'] / 1000:.1f} s | "
            f"{mx} ({avg}) | {lag:,} |"
        )
    print()
    print("Per endpoint (P50 / P95 / P99 ms, failures) / Uç nokta bazında:")
    print()
    names = [
        "auth.register",
        "accounts.balance",
        "payments.list",
        "payments.get",
        "payments.transfer",
        "payments.transfer.first",
        "payments.transfer.duplicate",
        "payments.deposit",
    ]
    print("| Endpoint | " + " | ".join(f"{u} users" for u in users) + " |")
    print("|---|" + "---|" * len(users))
    stats = {u: locust(u) for u in users}
    for name in names:
        cells = []
        for u in users:
            r = stats[u].get(name)
            cells.append(f"{r['50%']} / {r['95%']} / {r['99%']} ({r['Failure Count']})" if r else "–")
        print(f"| `{name}` | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main(sys.argv[1:] or ["100", "500", "1000"])
