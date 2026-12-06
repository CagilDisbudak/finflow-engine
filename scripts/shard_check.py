"""Verify sharded ledgers and tenants against the running stack (ADR-0015).

Çalışan sisteme karşı parçalı defterleri ve kiracıları doğrular.

1. an account opened in the "acme" entity lands in ledger shard 1 / "acme" hesabı defter parçası 1'de
2. a deposit to it is posted in shard 1 only / ona yatırım yalnızca parça 1'de
3. an inter-entity transfer (finflow → acme) completes; its entry has one part per shard, each balanced
4. the trial balance: every shard balanced, clearing mirrored / her parça dengeli, takas aynalı
5. the reversal reverses both parts; clearing for that payment nets to zero
6. reconciliation is BALANCED (account vs ledger and the event-sourced model included)
"""

from __future__ import annotations

import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from e2e_check import API, account, deposit, login, register, wait

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}", flush=True)
    return ok


def entries(admin, payment_id: str) -> list[dict]:
    return admin.get("/ledger/entries", payment_id=payment_id, page_size=20).json()["items"]


def balanced(entry: dict) -> bool:
    totals: dict[str, Decimal] = {}
    for line in entry["lines"]:
        cur = line.get("currency") or entry["currency"]
        amount = Decimal(line["amount"]) * (1 if line["direction"] == "DEBIT" else -1)
        totals[cur] = totals.get(cur, Decimal("0")) + amount
    return all(v == 0 for v in totals.values())


def main() -> int:
    admin = login("admin@finflow.local")
    admin.post("/admin/simulations/faults",
               {"service": "fraud", "fault": "force_fraud_decision", "value": "APPROVE", "ttl_seconds": 900})
    try:
        a, _ = register()
        b, _ = register()
        tenants = b.get("/accounts/tenants").json()
        check("the group has an 'acme' entity", "acme" in tenants.get("items", []), str(tenants))
        acc_a = account(a)
        r = b.post("/accounts", {"account_type": "CHECKING", "currency": "USD", "tenant": "acme"})
        acc_b = r.json()
        check("account opened in the acme entity", r.status_code == 201 and acc_b.get("tenant") == "acme",
              f"{r.status_code} {acc_b.get('tenant')}")
        time.sleep(2)
        dep = deposit(b, acc_b["id"], "10.00")
        parts = entries(admin, dep["id"])
        check("a deposit to an acme account is posted in shard 1 only",
              dep.get("status") == "COMPLETED" and [e["shard"] for e in parts] == [1], str([e["shard"] for e in parts]))
        deposit(a, acc_a["id"], "100.00")
        r = a.post("/payments/transfers", {"source_account_id": acc_a["id"], "destination_account_id": acc_b["id"],
                                           "amount": "40.00", "currency": "USD", "description": "inter-entity"},
                   uuid.uuid4().hex)
        pid = r.json()["id"]
        final = wait(a, pid)
        check("inter-entity transfer completes", final.get("status") == "COMPLETED", str(final.get("status")))
        parts = entries(admin, pid)
        shards = sorted(e["shard"] for e in parts)
        check("one part per shard, same reference", shards == [0, 1] and len({e["reference"] for e in parts}) == 1,
              str(shards))
        check("every part is balanced on its own", all(balanced(e) for e in parts))
        refs = {ln["account_ref"] for e in parts for ln in e["lines"]}
        check("clearing lines on both sides",
              {"SYSTEM:INTERSHARD:1:USD", "SYSTEM:INTERSHARD:0:USD"} <= refs, str(sorted(refs)))
        tb = admin.get("/ledger/trial-balance").json()
        check("trial balance: every shard balanced and clearing mirrored",
              tb["all_balanced"] and all(s["balanced"] for s in tb["shards"])
              and all(p["mirrored"] for p in tb["intershard"]), f"shards={tb['shards']} intershard={tb['intershard']}")
        bal_b = b.get(f"/accounts/{acc_b['id']}/balance").json()
        check("acme account balance = 10 + 40", Decimal(bal_b["available_balance"]) == Decimal("50"),
              bal_b["available_balance"])
        rv = admin.post(f"/payments/{pid}/reverse", {"reason": "shard check"}, uuid.uuid4().hex)
        rev = wait(admin, pid, until={"REVERSED", "FAILED"}) if rv.status_code == 202 else {}
        check("the inter-entity transfer can be reversed", rev.get("status") == "REVERSED",
              f"{rv.status_code} {rev.get('status')}")
        rev_parts = [e for e in entries(admin, pid) if e["entry_type"] == "REVERSAL"]
        check("the reversal reversed both parts", sorted(e["shard"] for e in rev_parts) == [0, 1]
              and all(balanced(e) for e in rev_parts), str([e["shard"] for e in rev_parts]))
        time.sleep(65)  # reconciliation treats payments of the last minute as in flight / son dakika işlemde sayılır
        report = admin.c.post(f"{API}/reconciliation/run", headers=admin.h, json={}, timeout=60).json()
        failing = {k: v["status"] for k, v in report["checks"].items() if v["status"] != "PASS"}
        check("reconciliation BALANCED with two shards", report["status"] == "BALANCED", str(failing))
    finally:
        admin.c.delete(f"{API}/admin/simulations/faults", headers=admin.h,
                       params={"service": "fraud", "fault": "force_fraud_decision"})
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} shard checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
