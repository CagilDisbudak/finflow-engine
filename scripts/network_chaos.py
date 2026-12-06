"""Network chaos against the running stack with Toxiproxy (real TCP faults, not in-process flags).

Toxiproxy ile çalışan sisteme karşı ağ kaosu (gerçek TCP hataları, süreç içi bayraklar değil).

    docker compose -f docker-compose.yml -f docker-compose.chaos.yml up -d --build
    .venv/bin/python scripts/network_chaos.py

Scenarios / Senaryolar:
1. ledger-db-latency   – 800 ms on every ledger DB round trip while transfers run → all complete.
2. ledger-db-outage    – the ledger loses its database for 20 s mid-flight → retries carry every saga through.
3. account-api-hang    – the account service stops answering in time (30 s delay, client timeout 3 s) → 503
                         after the timeout instead of a hung request; recovers as soon as the network does.
4. payment-db-resets   – connections to the payment DB are reset; the client retries with the same
                         Idempotency-Key → exactly one payment per key.
After every scenario: per-payment single balanced entry, global trial balance, no negative balance.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from e2e_check import API, Client, account, balance, deposit, login, register, wait

TOXI = os.getenv("TOXIPROXY_URL", "http://localhost:18474").rstrip("/")
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}", flush=True)
    return ok


# ------------------------------------------------------------------------------------- toxiproxy
def toxi(method: str, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
    r = httpx.request(method, f"{TOXI}{path}", json=body, timeout=10)
    if r.status_code >= 400 and not (method == "DELETE" and r.status_code == 404):
        raise RuntimeError(f"toxiproxy {method} {path}: {r.status_code} {r.text}")
    return r


def add_toxic(proxy: str, name: str, kind: str, attributes: dict[str, Any], stream: str = "downstream") -> None:
    toxi(
        "POST",
        f"/proxies/{proxy}/toxics",
        {"name": name, "type": kind, "stream": stream, "toxicity": 1.0, "attributes": attributes},
    )


def remove_toxic(proxy: str, name: str) -> None:
    toxi("DELETE", f"/proxies/{proxy}/toxics/{name}")


def set_enabled(proxy: str, enabled: bool) -> None:
    toxi("POST", f"/proxies/{proxy}", {"enabled": enabled})


def reset() -> None:
    toxi("POST", "/reset")


# ------------------------------------------------------------------------------------ helpers
def transfer(c: Client, src: str, dst: str, amount: str, tag: str, key: str | None = None) -> httpx.Response:
    return c.post(
        "/payments/transfers",
        {
            "source_account_id": src,
            "destination_account_id": dst,
            "amount": amount,
            "currency": "USD",
            "description": tag,
        },
        key or uuid.uuid4().hex,
    )


def verify_payments(admin: Client, label: str, payment_ids: list[str], owner: Client, timeout: float = 180) -> None:
    finals = [wait(owner, pid, timeout=timeout).get("status") for pid in payment_ids]
    check(f"{label}: every transfer completes", finals.count("COMPLETED") == len(payment_ids), str(finals))
    singles = []
    for pid in payment_ids:
        entries = admin.get("/ledger/entries", payment_id=pid).json()["items"]
        lines = [ln for e in entries for ln in e["lines"]]
        debits = sum(Decimal(ln["amount"]) for ln in lines if ln["direction"] == "DEBIT")
        credits = sum(Decimal(ln["amount"]) for ln in lines if ln["direction"] == "CREDIT")
        singles.append(len(entries) == 1 and debits == credits)
    check(
        f"{label}: exactly one balanced ledger entry per transfer",
        all(singles),
        f"{singles.count(True)}/{len(singles)}",
    )


def verify_books(admin: Client, label: str, accounts: list[tuple[Client, str]]) -> None:
    tb = admin.get("/ledger/trial-balance").json()
    check(f"{label}: trial balance balanced", tb.get("all_balanced") is True)
    check(f"{label}: no negative balance", all(balance(c, acc) >= 0 for c, acc in accounts))


# ---------------------------------------------------------------------------------- scenarios
def scenario_latency(admin: Client, a: Client, acc_a: str, acc_b: str) -> None:
    add_toxic("ledger_db", "latency", "latency", {"latency": 800, "jitter": 200})
    try:
        started = time.time()
        ids = [transfer(a, acc_a, acc_b, "10.00", "chaos latency").json()["id"] for _ in range(5)]
        verify_payments(admin, "ledger-db-latency", ids, a)
        check(
            "ledger-db-latency: the latency was really applied",
            time.time() - started > 3,
            f"{time.time() - started:.1f}s",
        )
    finally:
        remove_toxic("ledger_db", "latency")


def scenario_outage(admin: Client, a: Client, acc_a: str, acc_b: str) -> None:
    set_enabled("ledger_db", False)
    try:
        ids = [transfer(a, acc_a, acc_b, "7.00", "chaos outage").json()["id"] for _ in range(5)]
        time.sleep(8)
        stuck = [wait(a, pid, timeout=2, until={"COMPLETED"}).get("status") for pid in ids]
        check(
            "ledger-db-outage: nothing completes while the ledger DB is unreachable",
            "COMPLETED" not in stuck,
            str(stuck),
        )
        time.sleep(12)
    finally:
        set_enabled("ledger_db", True)
    verify_payments(admin, "ledger-db-outage", ids, a)


def scenario_account_hang(a: Client, acc_a: str) -> None:
    unknown = "FF00 0000 0000 0000 9" + str(int(time.time()) % 10)
    body = {"source_account_id": acc_a, "destination_account_number": unknown, "amount": "1.00", "currency": "USD"}
    # A 30 s response delay = an account service that never answers in time (the client timeout is 3 s).
    # 30 sn gecikme = zamanında hiç yanıt vermeyen hesap servisi (istemci zaman aşımı 3 sn).
    add_toxic("account_api", "hang", "latency", {"latency": 30000})
    try:
        started = time.time()
        r = a.post("/payments/transfers", body, uuid.uuid4().hex)
        took = time.time() - started
        check(
            "account-api-hang: the client timeout fires and payment answers 503 instead of hanging",
            r.status_code == 503 and 2.5 < took < 25,
            f"{r.status_code} in {took:.1f}s",
        )
    finally:
        remove_toxic("account_api", "hang")
    for _ in range(20):  # circuit breaker recovery window
        r = a.post("/payments/transfers", body, uuid.uuid4().hex)
        if r.status_code == 404:
            break
        time.sleep(2)
    check(
        "account-api-hang: recovers once the network is back (unknown account → 404)",
        r.status_code == 404,
        str(r.status_code),
    )


def scenario_resets(admin: Client, a: Client, acc_a: str, acc_b: str) -> None:
    key = f"chaos-reset-{uuid.uuid4().hex}"
    add_toxic("payment_db", "resets", "reset_peer", {"timeout": 50}, stream="upstream")
    failures = 0
    try:
        deadline = time.time() + 6
        while time.time() < deadline:
            r = transfer(a, acc_a, acc_b, "3.00", "chaos resets", key)
            failures += r.status_code >= 500
            time.sleep(0.5)
    finally:
        remove_toxic("payment_db", "resets")
    for _ in range(20):
        r = transfer(a, acc_a, acc_b, "3.00", "chaos resets", key)
        if r.status_code == 202:
            break
        time.sleep(1)
    check(
        "payment-db-resets: the client eventually gets 202 with the same key",
        r.status_code == 202,
        f"{r.status_code}, {failures} failed attempts during resets",
    )
    if r.status_code != 202:
        return
    pid = r.json()["id"]
    again = transfer(a, acc_a, acc_b, "3.00", "chaos resets", key)
    check(
        "payment-db-resets: same key → same payment (no duplicate)",
        again.status_code == 202 and again.json()["id"] == pid,
    )
    verify_payments(admin, "payment-db-resets", [pid], a)


def main() -> int:
    try:
        toxi("GET", "/proxies")
    except Exception as exc:
        print(f"Toxiproxy is not reachable at {TOXI} – start the stack with docker-compose.chaos.yml ({exc})")
        return 2
    reset()
    admin = login("admin@finflow.local")
    admin.post(
        "/admin/simulations/faults",
        {"service": "fraud", "fault": "force_fraud_decision", "value": "APPROVE", "ttl_seconds": 1800},
    )
    try:
        a, _ = register()
        b, _ = register()
        acc_a, acc_b = account(a)["id"], account(b)["id"]
        time.sleep(2)
        deposit(a, acc_a, "1000.00")
        scenario_latency(admin, a, acc_a, acc_b)
        scenario_outage(admin, a, acc_a, acc_b)
        scenario_account_hang(a, acc_a)
        scenario_resets(admin, a, acc_a, acc_b)
        verify_books(admin, "after all scenarios", [(a, acc_a), (b, acc_b)])
    finally:
        reset()
        admin.c.delete(
            f"{API}/admin/simulations/faults",
            headers=admin.h,
            params={"service": "fraud", "fault": "force_fraud_decision"},
        )
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} network chaos checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
