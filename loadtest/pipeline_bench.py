"""Settlement-pipeline benchmark: how many transfers per second does the saga pipeline *complete*?

Ödeme hattı ölçümü: saga hattı saniyede kaç transferi *tamamlıyor*?

Unlike the Locust run (which mixes reads, registrations and think time), this script isolates the asynchronous
pipeline: it funds a few synthetic customers, fires N transfers as fast as the API accepts them and then measures,
straight from the payment database, how fast they reach COMPLETED. While it runs it samples Kafka consumer lag per
group and container CPU, which shows *which* stage is the bottleneck.

    make load-prepare                                    # rate limits off, 5 % tracing
    .venv/bin/python loadtest/pipeline_bench.py --transfers 3000 --label baseline

Results are appended to ``loadtest/results/pipeline/<label>.json``. Synthetic data only.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import statistics
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx
import psycopg

API = os.getenv("GATEWAY_URL", "http://localhost:8800").rstrip("/") + "/api/v1"
PASSWORD = os.getenv("DEMO_USER_PASSWORD", "Demo!Pass2026")
PG = os.getenv("BENCH_PG_DSN", "postgresql://finflow:finflow@127.0.0.1:15432/finflow_payment")
OUT = Path(__file__).parent / "results" / "pipeline"
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED", "REVERSED")


def log(msg: str) -> None:
    print(f"[bench {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def login(client: httpx.Client, email: str, password: str = PASSWORD) -> str:
    r = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    return r.json()["tokens"]["access"]


def auth(token: str, key: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if key:
        h["Idempotency-Key"] = key
    return h


def make_customer(run: str, i: int) -> dict:
    with httpx.Client(timeout=60) as c:
        email = f"bench-{run}-{i}@finflow.local"
        r = c.post(f"{API}/auth/register", json={"email": email, "password": "Bench!Pass-2026", "first_name": "Bench",
                                                 "last_name": f"User{i}"})
        r.raise_for_status()
        token = r.json()["tokens"]["access"]
        a = c.post(f"{API}/accounts", headers=auth(token), json={"account_type": "CHECKING", "currency": "USD"}).json()
        b = c.post(f"{API}/accounts", headers=auth(token), json={"account_type": "SAVINGS", "currency": "USD"}).json()
        return {"token": token, "a": a["id"], "b": b["id"]}


def counts(conn: psycopg.Connection, tag: str) -> dict[str, int]:
    sql = "SELECT status, count(*) FROM payments WHERE description = %s GROUP BY status"
    rows = conn.execute(sql, (tag,)).fetchall()
    return {s: n for s, n in rows}


def wait_terminal(conn: psycopg.Connection, tag: str, expected: int, timeout: float) -> dict[str, int]:
    deadline = time.time() + timeout
    c: dict[str, int] = {}
    while time.time() < deadline:
        c = counts(conn, tag)
        if sum(c.get(s, 0) for s in TERMINAL) >= expected:
            return c
        time.sleep(1)
    return c


def lag_by_group() -> dict[str, int]:
    out = subprocess.run(
        ["docker", "compose", "exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh",
         "--bootstrap-server", "localhost:9092", "--describe", "--all-groups"],
        capture_output=True, text=True, timeout=60,
    ).stdout
    lag: dict[str, int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[0] != "GROUP" and parts[5].isdigit():
            lag[parts[0]] = lag.get(parts[0], 0) + int(parts[5])
    return lag


def cpu_by_container() -> dict[str, float]:
    out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}}"],
                         capture_output=True, text=True, timeout=60).stdout
    cpu = {}
    for line in out.splitlines():
        name, _, pct = line.rpartition(" ")
        if name.startswith("finflow-"):
            cpu[name.removeprefix("finflow-").removesuffix("-1")] = float(pct.rstrip("%") or 0)
    return cpu


class Sampler(threading.Thread):
    """Samples status counts every 2 s and lag / CPU every ~10 s. / Durum, gecikme ve CPU örnekler."""

    def __init__(self, tag: str) -> None:
        super().__init__(daemon=True)
        self.tag = tag
        self.stop = threading.Event()
        self.timeline: list[dict] = []
        self.lag: list[dict] = []
        self.cpu: list[dict] = []

    def run(self) -> None:
        conn = psycopg.connect(PG, autocommit=True)
        last_slow = 0.0
        while not self.stop.is_set():
            now = time.time()
            self.timeline.append({"t": now, **counts(conn, self.tag)})
            if now - last_slow > 10:
                last_slow = now
                threading.Thread(target=self._slow, args=(now,), daemon=True).start()
            self.stop.wait(2)

    def _slow(self, now: float) -> None:
        try:
            self.lag.append({"t": now, **lag_by_group()})
            self.cpu.append({"t": now, **cpu_by_container()})
        except Exception as exc:  # sampling must never break the benchmark
            log(f"sampler error: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--customers", type=int, default=20)
    ap.add_argument("--transfers", type=int, default=3000)
    ap.add_argument("--concurrency", type=int, default=32)
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--label", default="run")
    args = ap.parse_args()

    run = uuid.uuid4().hex[:8]
    tag = f"pipeline-bench {run}"
    admin_client = httpx.Client(timeout=30)
    admin = login(admin_client, "admin@finflow.local")
    force_approve = {"service": "fraud", "fault": "force_fraud_decision", "value": "APPROVE", "ttl_seconds": 3600}
    admin_client.post(f"{API}/admin/simulations/faults", headers=auth(admin), json=force_approve)
    conn = psycopg.connect(PG, autocommit=True)
    try:
        log(f"run {run}: creating {args.customers} synthetic customers")
        with cf.ThreadPoolExecutor(8) as pool:
            customers = list(pool.map(lambda i: make_customer(run, i), range(args.customers)))
        time.sleep(3)  # account.created → payment / ledger projections
        fund_tag = f"pipeline-fund {run}"
        with httpx.Client(timeout=30) as c:
            for cu in customers:
                c.post(f"{API}/payments/deposits", headers=auth(cu["token"], uuid.uuid4().hex),
                       json={"account_id": cu["a"], "amount": "50000.00", "currency": "USD", "description": fund_tag})
        funded = wait_terminal(conn, fund_tag, len(customers), 300)
        log(f"funding deposits: {funded}")

        sampler = Sampler(tag)
        sampler.start()
        accepted: list[float] = []
        rejected: dict[str, int] = {}
        lock = threading.Lock()
        local = threading.local()

        def fire(i: int) -> None:
            if not hasattr(local, "c"):
                local.c = httpx.Client(timeout=60)
            cu = customers[i % len(customers)]
            r = local.c.post(f"{API}/payments/transfers", headers=auth(cu["token"], uuid.uuid4().hex),
                             json={"source_account_id": cu["a"], "destination_account_id": cu["b"], "amount": "1.00",
                                   "currency": "USD", "description": tag})
            with lock:
                if r.status_code == 202:
                    accepted.append(time.time())
                else:
                    rejected[str(r.status_code)] = rejected.get(str(r.status_code), 0) + 1

        log(f"firing {args.transfers} transfers with concurrency {args.concurrency}")
        t0 = time.time()
        with cf.ThreadPoolExecutor(args.concurrency) as pool:
            list(pool.map(fire, range(args.transfers)))
        t_fire = time.time() - t0
        log(f"accepted {len(accepted)} in {t_fire:.1f} s ({len(accepted) / t_fire:.1f}/s), rejected {rejected}")

        final = wait_terminal(conn, tag, len(accepted), args.timeout)
        sampler.stop.set()
        sampler.join(5)
        rows = conn.execute(
            "SELECT extract(epoch from created_at), extract(epoch from completed_at) FROM payments "
            "WHERE description = %s AND status = 'COMPLETED'", (tag,)).fetchall()
        created = [float(a) for a, _ in rows]
        done = sorted(float(b) for _, b in rows)
        lat = sorted(b - a for a, b in ((float(x), float(y)) for x, y in rows))
        span = (done[-1] - min(created)) if done else 0
        # Peak completion rate over any 10-second window.
        peak = 0.0
        j = 0
        for i_, t in enumerate(done):
            while done[j] < t - 10:
                j += 1
            peak = max(peak, (i_ - j + 1) / 10)
        max_lag: dict[str, int] = {}
        for snap in sampler.lag:
            for g, v in snap.items():
                if g != "t":
                    max_lag[g] = max(max_lag.get(g, 0), v)
        avg_cpu: dict[str, float] = {}
        busy = [s for s in sampler.cpu]
        for name in {k for s in busy for k in s if k != "t"}:
            vals = [s.get(name, 0.0) for s in busy]
            avg_cpu[name] = round(statistics.mean(vals), 1)
        result = {
            "label": args.label, "run": run, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "customers": args.customers, "transfers": args.transfers, "concurrency": args.concurrency,
            "accepted": len(accepted), "accept_rate_per_s": round(len(accepted) / t_fire, 1), "rejected": rejected,
            "final_status": final, "completed": len(done),
            "completed_tps_overall": round(len(done) / span, 2) if span else 0,
            "completed_tps_peak_10s": round(peak, 2),
            "saga_latency_s": {"p50": round(lat[len(lat) // 2], 2), "p95": round(lat[int(len(lat) * 0.95)], 2),
                               "max": round(lat[-1], 2)} if lat else {},
            "max_lag_by_group": dict(sorted(max_lag.items(), key=lambda kv: -kv[1])),
            "avg_cpu_percent": dict(sorted(avg_cpu.items(), key=lambda kv: -kv[1])[:12]),
        }
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{args.label}.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))
        return 0
    finally:
        admin_client.delete(f"{API}/admin/simulations/faults", headers=auth(admin),
                            params={"service": "fraud", "fault": "force_fraud_decision"})


if __name__ == "__main__":
    raise SystemExit(main())
