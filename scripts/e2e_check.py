"""End-to-end verification of financial invariants against the running stack.

Çalışan sisteme karşı finansal değişmezlerin uçtan uca doğrulaması.

    .venv/bin/python scripts/e2e_check.py            # GATEWAY_URL=http://localhost:8800 DEMO_USER_PASSWORD=...

Checks / Kontroller: deposit, transfer, idempotent replay + 409 on payload mismatch, concurrent withdrawals
(no double spending), object-level authorization, ledger balance per payment + global trial balance,
reversal with compensating entries, refunds bounded by the original amount, saga visibility,
reconciliation and event explorer.
"""

from __future__ import annotations

import concurrent.futures as cf
import os
import sys
import time
import uuid
from decimal import Decimal
from typing import Any

import httpx

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8800").rstrip("/")
API = f"{GATEWAY}/api/v1"
PASSWORD = os.getenv("DEMO_USER_PASSWORD", "Demo!Pass2026")
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "REVERSED"}
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}", flush=True)
    return ok


class Client:
    def __init__(self, token: str) -> None:
        self.h = {"Authorization": f"Bearer {token}"}
        self.c = httpx.Client(timeout=30)

    def get(self, path: str, **params: Any) -> httpx.Response:
        return self.c.get(f"{API}{path}", headers=self.h, params=params or None)

    def post(self, path: str, body: dict | None = None, key: str | None = None) -> httpx.Response:
        headers = dict(self.h)
        if key:
            headers["Idempotency-Key"] = key
        return self.c.post(f"{API}{path}", headers=headers, json=body or {})


def register() -> tuple[Client, dict]:
    email = f"e2e-{uuid.uuid4().hex[:10]}@finflow.local"
    r = httpx.post(
        f"{API}/auth/register",
        json={
            "email": email,
            "password": "E2e!Password-1",
            "first_name": "E2E",
            "last_name": "Check",
            "phone": "+900000000001",
        },
        timeout=30,
    )
    r.raise_for_status()
    body = r.json()
    return Client(body["tokens"]["access"]), body["user"]


def login(email: str) -> Client:
    r = httpx.post(f"{API}/auth/login", json={"email": email, "password": PASSWORD}, timeout=30)
    r.raise_for_status()
    return Client(r.json()["tokens"]["access"])


def account(c: Client, currency: str = "USD", kind: str = "CHECKING") -> dict:
    r = c.post("/accounts", {"account_type": kind, "currency": currency})
    r.raise_for_status()
    return r.json()


def wait(c: Client, pid: str, timeout: float = 90, until: set[str] = TERMINAL) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        r = c.get(f"/payments/{pid}")
        if r.status_code == 200:
            body = r.json()
            if body["status"] in until:
                return body
        time.sleep(1)
    return body


def balance(c: Client, acc_id: str) -> Decimal:
    r = c.get(f"/accounts/{acc_id}/balance")
    r.raise_for_status()
    return Decimal(r.json()["available_balance"])


def deposit(c: Client, acc_id: str, amount: str) -> dict:
    r = c.post("/payments/deposits", {"account_id": acc_id, "amount": amount, "currency": "USD"}, uuid.uuid4().hex)
    r.raise_for_status()
    return wait(c, r.json()["id"])


def main() -> int:
    admin = login("admin@finflow.local")
    # Fresh synthetic customers doing rapid payments legitimately trip the fraud velocity/new-account rules and
    # would be parked for manual review; force APPROVE for this run (fraud behaviour has its own tests).
    # Hızlı ödeme yapan yeni müşteriler dolandırıcılık kurallarına takılır; bu çalışma için APPROVE zorlanır.
    admin.post(
        "/admin/simulations/faults",
        {"service": "fraud", "fault": "force_fraud_decision", "value": "APPROVE", "ttl_seconds": 900},
    )
    try:
        return run_checks(admin)
    finally:
        admin.c.delete(
            f"{API}/admin/simulations/faults",
            headers=admin.h,
            params={"service": "fraud", "fault": "force_fraud_decision"},
        )


def run_checks(admin: Client) -> int:
    a, _a_user = register()
    b, _b_user = register()
    acc_a, acc_b = account(a), account(b)
    time.sleep(2)

    d = deposit(a, acc_a["id"], "1000.00")
    check("deposit completes", d.get("status") == "COMPLETED", d.get("status", "timeout"))
    check("deposit balance", balance(a, acc_a["id"]) == Decimal("1000.00"))

    key = f"e2e-{uuid.uuid4().hex}"
    body = {
        "source_account_id": acc_a["id"],
        "destination_account_id": acc_b["id"],
        "amount": "200.00",
        "currency": "USD",
        "description": "e2e transfer",
    }
    r1 = a.post("/payments/transfers", body, key)
    check("transfer accepted (202)", r1.status_code == 202, str(r1.status_code))
    pid = r1.json()["id"]
    r2 = a.post("/payments/transfers", body, key)
    check("idempotent replay returns same payment", r2.status_code == 202 and r2.json()["id"] == pid)
    check("replay header Idempotent-Replayed", r2.headers.get("Idempotent-Replayed") == "true")
    r3 = a.post("/payments/transfers", {**body, "amount": "201.00"}, key)
    check(
        "same key, different payload → 409",
        r3.status_code == 409 and r3.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED",
    )
    r4 = a.post("/payments/transfers", body)
    check("missing Idempotency-Key → 428", r4.status_code == 428, str(r4.status_code))
    r5 = a.c.post(
        f"{API}/payments/transfers",
        headers={**a.h, "Idempotency-Key": uuid.uuid4().hex},
        json={**body, "amount": 200.0},
    )
    check("float amount rejected", r5.status_code == 400, str(r5.status_code))

    t = wait(a, pid)
    check("transfer completes", t.get("status") == "COMPLETED", t.get("status", "timeout"))
    check(
        "balances A=800 B=200",
        balance(a, acc_a["id"]) == Decimal("800.00") and balance(b, acc_b["id"]) == Decimal("200.00"),
    )
    hist = [h["to_status"] for h in t.get("status_history", [])]
    check(
        "full lifecycle history",
        hist[:1] == ["CREATED"] and hist[-1:] == ["COMPLETED"] and "FUNDS_RESERVED" in hist,
        " → ".join(hist),
    )

    entries = admin.get("/ledger/entries", payment_id=pid).json()["items"]
    lines = [ln for e in entries for ln in e["lines"]]
    debits = sum(Decimal(ln["amount"]) for ln in lines if ln["direction"] == "DEBIT")
    credits = sum(Decimal(ln["amount"]) for ln in lines if ln["direction"] == "CREDIT")
    check(
        "exactly one balanced ledger entry for the transfer",
        len(entries) == 1 and debits == credits == Decimal("200.00"),
    )

    sagas = a.get(f"/sagas/{pid}")
    steps = [s["step"] for s in sagas.json()["items"][0]["steps"]] if sagas.status_code == 200 else []
    check(
        "saga steps visible to owner", {"RESERVE_FUNDS", "POST_LEDGER", "CAPTURE_FUNDS"} <= set(steps), ",".join(steps)
    )

    # authorization / yetkilendirme
    check("other customer cannot read account (404)", b.get(f"/accounts/{acc_a['id']}").status_code == 404)
    stranger, _ = register()
    check("recipient can read the incoming payment", b.get(f"/payments/{pid}").status_code == 200)
    check("unrelated customer cannot read payment (404)", stranger.get(f"/payments/{pid}").status_code == 404)
    check("unrelated customer cannot read saga (404)", stranger.get(f"/sagas/{pid}").status_code == 404)
    check("customer cannot read trial balance (403)", a.get("/ledger/trial-balance").status_code == 403)

    # concurrency / eşzamanlılık
    c_client, _ = register()
    acc_c = account(c_client)
    time.sleep(2)
    deposit(c_client, acc_c["id"], "1000.00")

    def withdraw(_: int) -> str | None:
        r = c_client.post(
            "/payments/withdrawals",
            {"account_id": acc_c["id"], "amount": "200.00", "currency": "USD"},
            uuid.uuid4().hex,
        )
        return r.json()["id"] if r.status_code == 202 else None

    with cf.ThreadPoolExecutor(10) as pool:
        ids = [i for i in pool.map(withdraw, range(10)) if i]
    finals = [wait(c_client, i, timeout=120).get("status") for i in ids]
    completed = finals.count("COMPLETED")
    check("10 concurrent 200 withdrawals on 1000 → exactly 5 complete", completed == 5, f"{finals}")
    check("no negative balance after concurrency", balance(c_client, acc_c["id"]) == Decimal("0.00"))

    # reversal / ters kayıt
    rv = admin.post(f"/payments/{pid}/reverse", {"reason": "e2e reversal"}, uuid.uuid4().hex)
    check("reversal accepted", rv.status_code == 202, str(rv.status_code))
    rvd = wait(a, pid, until={"REVERSED"}, timeout=90)
    check("payment reversed", rvd.get("status") == "REVERSED", rvd.get("status", "timeout"))
    check(
        "balances restored A=1000 B=0",
        balance(a, acc_a["id"]) == Decimal("1000.00") and balance(b, acc_b["id"]) == Decimal("0.00"),
    )
    refs = sorted(e["reference"][:4] for e in admin.get("/ledger/entries", payment_id=pid).json()["items"])
    check("ledger keeps original + compensating entry", refs == ["PAY-", "REV-"], str(refs))

    # refund / iade
    k2 = uuid.uuid4().hex
    p2 = a.post("/payments/transfers", {**body, "amount": "100.00"}, k2).json()["id"]
    wait(a, p2)
    rf = b.post(f"/payments/{p2}/refund", {"amount": "60.00", "reason": "partial refund"}, uuid.uuid4().hex)
    check("partial refund accepted", rf.status_code == 202, str(rf.status_code))
    if rf.status_code == 202:
        check("refund completes", wait(b, rf.json()["id"]).get("status") == "COMPLETED")
    over = b.post(f"/payments/{p2}/refund", {"amount": "50.00", "reason": "too much"}, uuid.uuid4().hex)
    check("refund above remaining → 422", over.status_code == 422, str(over.status_code))

    # cross-currency transfer / dövizli transfer
    eur_acc = account(b, currency="EUR")
    time.sleep(2)
    q = a.post("/payments/fx/quotes", {"source_currency": "USD", "destination_currency": "EUR", "amount": "100.00"})
    check("FX quote issued", q.status_code == 201, str(q.status_code))
    quote = q.json()
    fx_body = {"source_account_id": acc_a["id"], "destination_account_id": eur_acc["id"], "amount": "100.00",
               "currency": "USD", "fx_quote_id": quote["id"], "description": "e2e fx"}
    no_quote = a.post("/payments/transfers", {k: v for k, v in fx_body.items() if k != "fx_quote_id"},
                      uuid.uuid4().hex)
    check("FX transfer without quote → 422 FX_QUOTE_REQUIRED",
          no_quote.status_code == 422 and no_quote.json()["error"]["code"] == "FX_QUOTE_REQUIRED")
    usd_before = balance(a, acc_a["id"])
    fx_resp = a.post("/payments/transfers", fx_body, uuid.uuid4().hex)
    check("FX transfer accepted", fx_resp.status_code == 202, f"{fx_resp.status_code} {fx_resp.text[:200]}")
    fx_pid = fx_resp.json()["id"]
    reuse = a.post("/payments/transfers", fx_body, uuid.uuid4().hex)
    check("FX quote is single-use", reuse.status_code == 422 and reuse.json()["error"]["code"] == "FX_QUOTE_INVALID")
    fx_done = wait(a, fx_pid)
    received = Decimal(quote["destination_amount"])
    check("FX transfer completes with the quoted amount",
          fx_done.get("status") == "COMPLETED" and Decimal(fx_done.get("destination_amount") or 0) == received,
          f"{fx_done.get('status')} {fx_done.get('destination_amount')}")
    check("FX balances: source −100.00 USD, destination +quoted EUR",
          balance(a, acc_a["id"]) == usd_before - Decimal("100.00") and balance(b, eur_acc["id"]) == received)
    fx_entries = admin.get("/ledger/entries", payment_id=fx_pid).json()["items"]
    fx_lines = [ln for e in fx_entries for ln in e["lines"]]
    per_ccy: dict[str, Decimal] = {}
    for ln in fx_lines:
        ccy = ln.get("currency") or fx_entries[0]["currency"]
        per_ccy[ccy] = per_ccy.get(ccy, Decimal("0")) + (Decimal(ln["amount"]) if ln["direction"] == "DEBIT"
                                                          else -Decimal(ln["amount"]))
    check("FX ledger entry balances in USD and EUR",
          len(fx_entries) == 1 and set(per_ccy) == {"USD", "EUR"} and all(v == 0 for v in per_ccy.values()),
          str(per_ccy))
    fx_rev = admin.post(f"/payments/{fx_pid}/reverse", {"reason": "e2e fx reversal"}, uuid.uuid4().hex)
    fx_reversed = wait(a, fx_pid, until={"REVERSED"}, timeout=90)
    check("FX reversal restores both currencies",
          fx_rev.status_code == 202 and fx_reversed.get("status") == "REVERSED"
          and balance(a, acc_a["id"]) == usd_before and balance(b, eur_acc["id"]) == Decimal("0.00"))
    reval = admin.post("/ledger/fx/revaluations")
    check("FX revaluation runs", reval.status_code == 201, f"{reval.status_code} {reval.text[:200]}")

    tb = admin.get("/ledger/trial-balance").json()
    check("global trial balance balanced", tb.get("all_balanced") is True, str(tb.get("currencies")))

    rec = admin.post("/reconciliation/run")
    if rec.status_code in (200, 201):
        report = rec.json()
        bad = [x for x in report.get("discrepancies", []) if x["severity"] in ("HIGH", "CRITICAL")]
        check("reconciliation has no HIGH/CRITICAL discrepancies", not bad, f"status={report.get('status')} {bad[:3]}")
    else:
        check("reconciliation run", False, f"{rec.status_code} {rec.text[:200]}")

    ev = admin.get("/events", search=pid)
    check("event explorer shows payment events", ev.status_code == 200 and ev.json().get("total", 0) > 0)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
