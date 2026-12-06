"""Record the README GIFs against the running stack. / README GIF'lerini çalışan sistem üzerinde kaydeder.

    pip install playwright pillow            # plus a local Google Chrome
    docker compose up -d && docker compose run --rm seed
    python scripts/record_gifs.py            # all scenes → docs/gifs/*.gif
    python scripts/record_gifs.py fx_transfer fx_admin

Every scene drives the real UI with a visible cursor; nothing is mocked. Some scenes create synthetic data
(a reversal, a registration, a cross-currency transfer). / Bazı sahneler sentetik veri oluşturur.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from gif_recorder import BASE, PASSWORD, Recorder, browser, login, save_gif

OUT = str(Path(__file__).resolve().parent.parent / "docs" / "gifs")
API = "http://localhost:8800/api/v1"


def api(method: str, path: str, body: Any = None, token: str | None = None, key: str | None = None) -> Any:
    req = urllib.request.Request(f"{API}{path}", method=method, data=json.dumps(body).encode() if body else None)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("Idempotency-Key", key)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


def token(email: str) -> str:
    return api("POST", "/auth/login", {"email": email, "password": PASSWORD})["tokens"]["access"]


def force_approve(tok: str, on: bool = True) -> None:
    if on:
        api("POST", "/admin/simulations/faults",
            {"service": "fraud", "fault": "force_fraud_decision", "value": "APPROVE", "ttl_seconds": 300}, tok)
    else:
        req = urllib.request.Request(f"{API}/admin/simulations/faults?service=fraud&fault=force_fraud_decision",
                                     method="DELETE")
        req.add_header("Authorization", f"Bearer {tok}")
        urllib.request.urlopen(req, timeout=20)


def wait_payment(tok: str, pid: str, timeout: float = 60) -> str:
    deadline = time.time() + timeout
    status = ""
    while time.time() < deadline:
        status = api("GET", f"/payments/{pid}", token=tok)["status"]
        if status in {"COMPLETED", "FAILED", "REJECTED", "CANCELLED", "REVERSED"}:
            break
        time.sleep(1)
    return status


def inter_entity_transfer() -> None:
    """A synthetic customer moves money from a finflow account to an acme account: one entry part per ledger shard,
    mirrored clearing (ADR-0015). / Sentetik müşteri finflow hesabından acme hesabına para gönderir: defter parçası
    başına bir kayıt, aynalı takas."""
    admin = token("admin@finflow.local")
    force_approve(admin)
    try:
        reg = api("POST", "/auth/register", {"email": f"gif-{uuid.uuid4().hex[:8]}@finflow.local",
                                             "password": "Gif!Password-1", "first_name": "Deniz", "last_name": "Acar",
                                             "phone": "+900000000002"})
        tok = reg["tokens"]["access"]
        src = api("POST", "/accounts", {"account_type": "CHECKING", "currency": "USD"}, tok)
        dst = api("POST", "/accounts", {"account_type": "CHECKING", "currency": "USD", "tenant": "acme",
                                        "nickname": "Acme payroll"}, tok)
        time.sleep(2)  # account.created reaches the ledger / hesap olayı deftere ulaşsın
        dep = api("POST", "/payments/deposits", {"account_id": src["id"], "amount": "250.00", "currency": "USD"},
                  tok, uuid.uuid4().hex)
        wait_payment(tok, dep["id"])
        tr = api("POST", "/payments/transfers", {"source_account_id": src["id"], "destination_account_id": dst["id"],
                                                 "amount": "120.00", "currency": "USD",
                                                 "description": "Inter-entity transfer"}, tok, uuid.uuid4().hex)
        print("inter-entity transfer:", wait_payment(tok, tr["id"]))
    finally:
        force_approve(admin, False)


def settle(page, ms: int = 700) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(ms)


def finish(rec: Recorder, name: str, **kw: Any) -> None:
    end = rec.stop()
    save_gif(rec.frames, end, f"{OUT}/{name}.gif", **kw)
    print(name, len(rec.frames), "frames")


# ------------------------------------------------------------------------------------------- scenes
def s_login(page) -> None:
    page.goto(f"{BASE}/login")
    settle(page, 1000)
    rec = Recorder(page)
    rec.start()
    rec.hold(1200)
    rec.move_to(page.get_by_label("E-mail"), 600)
    rec.hold(500)
    rec.move_to(page.get_by_role("button", name="Sign in with Dex"), 600)  # OIDC SSO (ADR-0012)
    rec.hold(900)
    rec.move_to(page.get_by_role("button", name="Operator"), 500)
    rec.move_to(page.get_by_role("button", name="Admin"), 400)
    rec.click(page.get_by_role("button", name="Sign in", exact=True), 600)
    page.wait_for_url("**/dashboard")
    settle(page, 2600)
    rec.move(700, 450, 500)
    rec.scroll(380, 900)
    rec.hold(1500)
    finish(rec, "01-login-dashboard")


def s_transfer(page) -> None:
    tok = token("admin@finflow.local")
    force_approve(tok)
    try:
        login(page, "alice@finflow.local")
        page.goto(f"{BASE}/transfer")
        settle(page)
        rec = Recorder(page)
        rec.start()
        rec.hold(600)
        rec.click(page.get_by_role("combobox").first)
        rec.click(page.get_by_role("option").filter(has_text="Main"), 350)
        rec.click(page.get_by_role("tab", name="My account"))
        rec.click(page.get_by_role("combobox", name="To"))
        rec.click(page.get_by_role("option").filter(has_text="Savings"), 350)
        rec.type(page.get_by_label("Amount (USD)"), "125.00", 90)
        rec.type(page.get_by_label("Description"), "Monthly savings", 40)
        rec.click(page.get_by_role("button", name="Send transfer"), 500)
        page.wait_for_url("**/payments/**")
        page.get_by_text("Completed").first.wait_for(timeout=30000)
        settle(page, 2500)
        rec.move(640, 500, 500)
        rec.scroll(350, 900)
        rec.hold(1500)
        finish(rec, "02-transfer-flow")
    finally:
        force_approve(tok, on=False)


def s_lifecycle(page) -> None:
    login(page)
    page.goto(f"{BASE}/lifecycle")
    settle(page)
    rec = Recorder(page)
    rec.start()
    rec.hold(800)
    rec.click(page.get_by_text("e2e transfer").first, 600)
    settle(page, 2000)
    rec.move(640, 520, 400)
    rec.scroll(450, 1200)
    rec.hold(1200)
    rec.scroll(450, 1200)
    rec.hold(1800)
    finish(rec, "03-payment-lifecycle")


def s_ledger(page) -> None:
    inter_entity_transfer()
    login(page)
    page.goto(f"{BASE}/ledger")
    settle(page)
    rec = Recorder(page)
    rec.start()
    rec.hold(900)
    rec.move_to(page.get_by_text("All currencies balanced"), 600)
    rec.hold(700)
    shards = page.get_by_test_id("ledger-shards")  # per-shard balance + mirrored clearing (ADR-0015)
    if shards.count():
        rec.move_to(shards, 600)
        rec.hold(1800)
    badge = page.locator("tbody").get_by_text("Shard 1").first
    if badge.count():
        rec.move_to(badge, 600)
        rec.hold(900)
    rec.click(page.locator("tbody tr").first, 600, 900)
    rec.scroll(300, 800)
    rec.hold(1200)
    rec.scroll(-300, 600)
    rec.click(page.get_by_role("tab", name="Ledger accounts"), 600, 1500)
    rec.hold(1200)
    finish(rec, "04-ledger-explorer")


def s_fraud(page) -> None:
    login(page, "analyst@finflow.local")
    page.goto(f"{BASE}/fraud")
    settle(page, 1200)
    rec = Recorder(page)
    rec.start()
    rec.hold(1000)
    rec.move(640, 500, 400)
    rec.scroll(520, 1000)
    rec.hold(700)
    row = page.locator("tbody tr.cursor-pointer").filter(has_text="Open").first
    rec.click(row.locator("td").nth(1), 600)
    page.wait_for_url("**/fraud/alerts/**")
    settle(page, 1800)
    rec.move(640, 520, 400)
    rec.scroll(400, 1000)
    rec.hold(1800)
    finish(rec, "05-fraud-review")


def s_health(page) -> None:
    login(page)
    page.goto(f"{BASE}/health")
    settle(page, 1200)
    rec = Recorder(page)
    rec.start()
    rec.hold(1000)
    rec.click(page.get_by_role("button", name="Refresh"), 600, 1200)
    rec.move(640, 500, 400)
    rec.scroll(500, 1100)
    rec.hold(900)
    rec.scroll(600, 1100)
    rec.hold(1500)
    finish(rec, "06-service-health")


def s_events(page) -> None:
    login(page)
    page.goto(f"{BASE}/events")
    settle(page, 1200)
    rec = Recorder(page)
    rec.start()
    rec.hold(1000)
    rec.move_to(page.get_by_text("dlq.payment-service").first, 600)
    rec.hold(600)
    rec.type(page.get_by_placeholder("funds.reserved"), "payment.completed", 55)
    page.get_by_placeholder("funds.reserved").press("Enter")
    settle(page, 1500)
    rec.click(page.locator("tbody tr").first, 600, 1500)
    rec.hold(1800)
    finish(rec, "07-kafka-events")


def s_simulation(page) -> None:
    login(page)
    page.goto(f"{BASE}/admin/simulations")
    settle(page, 1000)
    rec = Recorder(page)
    rec.start()
    rec.hold(900)
    card = page.locator("div", has=page.get_by_text("duplicate-request-timeout", exact=True)).filter(
        has=page.get_by_role("button", name="Run scenario")).last
    rec.click(card.get_by_role("button", name="Run scenario"), 700, 800)
    deadline = time.time() + 60
    while time.time() < deadline and not page.get_by_text("Passed").count():
        page.wait_for_timeout(1000)
    settle(page, 2000)
    rec.move(640, 520, 400)
    rec.scroll(300, 900)
    rec.hold(2000)
    finish(rec, "08-failure-simulation", speed=2.0)


def s_recon(page) -> None:
    login(page)
    page.goto(f"{BASE}/reconciliation")
    settle(page, 1000)
    rec = Recorder(page)
    rec.start()
    rec.hold(900)
    rec.click(page.get_by_role("button", name="Run now"), 700)
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="Run now").wait_for(timeout=40000)
    settle(page, 1500)
    rec.click(page.get_by_role("button", name="View").first, 700, 1500)
    rec.move(640, 520, 400)
    rec.scroll(300, 900)
    rec.hold(2000)
    finish(rec, "09-reconciliation")


def s_i18n(page) -> None:
    login(page)
    settle(page, 1500)
    rec = Recorder(page)
    rec.start()
    rec.hold(900)
    rec.click(page.get_by_role("button", name="Language"), 600, 400)
    rec.click(page.get_by_role("menuitemradio", name="Türkçe"), 400, 1500)
    rec.click(page.get_by_role("button", name="Tema"), 600, 400)
    rec.click(page.get_by_role("menuitemradio", name="Koyu"), 400, 1600)
    rec.move(700, 450, 400)
    rec.scroll(400, 900)
    rec.hold(900)
    rec.click(page.locator("aside a[href='/ledger']"), 700, 1800)
    rec.click(page.locator("aside a[href='/admin/simulations']"), 700, 1800)
    finish(rec, "10-turkish-dark-mode")


def s_accounts(page) -> None:
    login(page, "alice@finflow.local")
    page.goto(f"{BASE}/accounts")
    settle(page)
    rec = Recorder(page)
    rec.start()
    rec.hold(1000)
    rec.click(page.get_by_role("button", name="Open account"), 600)  # entity select (ADR-0015)
    settle(page, 600)
    rec.click(page.locator("#tenant"), 500, 400)
    rec.move_to(page.get_by_role("option").last, 500)
    rec.hold(900)
    page.keyboard.press("Escape")
    rec.hold(300)
    page.keyboard.press("Escape")
    rec.hold(500)
    rec.click(page.locator("a[href^='/accounts/']").first, 600)
    settle(page, 1500)
    rec.move(640, 520, 400)
    rec.scroll(450, 1100)
    rec.hold(1000)
    rec.move_to(page.get_by_text("Event-sourced balance"), 700)  # time-travel card (ADR-0010)
    rec.hold(1600)
    rec.click(page.locator("aside a[href='/wallets']"), 700)
    settle(page, 1200)
    rec.click(page.get_by_role("combobox").first, 500)
    rec.click(page.get_by_role("option").first, 400, 600)
    rec.type(page.get_by_placeholder("FF12 3456 7890 1234 56"), "FF12 3456 7890 1234 56", 35)
    rec.hold(1500)
    finish(rec, "11-accounts-wallets")


def s_history(page) -> None:
    login(page)
    page.goto(f"{BASE}/transactions")
    settle(page, 1500)
    page.get_by_role("combobox").first.wait_for(state="visible")
    rec = Recorder(page)
    rec.start()
    rec.hold(900)
    rec.click(page.get_by_role("combobox").first, 500)
    rec.click(page.get_by_role("option", name="Completed"), 400, 1300)
    rec.click(page.get_by_role("combobox").nth(1), 500)
    rec.click(page.get_by_role("option", name="Transfer", exact=True), 400, 1300)
    rec.move(640, 560, 400)
    rec.scroll(350, 900)
    rec.hold(600)
    rec.scroll(-350, 700)
    rec.move_to(page.get_by_role("button", name="CSV"), 500)
    rec.move_to(page.get_by_role("button", name="PDF"), 400)
    rec.hold(800)
    rec.click(page.locator("tbody tr").first, 600)
    settle(page, 1800)
    finish(rec, "12-transaction-history")


def s_reversal(page) -> None:
    tok = token("admin@finflow.local")
    force_approve(tok)
    try:
        alice = token("alice@finflow.local")
        accs = api("GET", "/accounts?page_size=50", None, alice)["items"]
        main = next(a for a in accs if a["account_type"] == "CHECKING" and a["currency"] == "USD")
        sav = next(a for a in accs if a["account_type"] == "SAVINGS")
        pid = api("POST", "/payments/transfers", {
            "source_account_id": main["id"], "destination_account_id": sav["id"], "amount": "42.00",
            "currency": "USD", "description": "Reversal demo / Ters kayıt örneği"}, alice,
            key=f"gif-reversal-{int(time.time())}")["id"]
        for _ in range(60):
            if api("GET", f"/payments/{pid}", None, alice)["status"] == "COMPLETED":
                break
            time.sleep(1)
    finally:
        force_approve(tok, on=False)
    login(page, "operator@finflow.local")
    page.goto(f"{BASE}/payments/{pid}")
    settle(page, 1200)
    rec = Recorder(page)
    rec.start()
    rec.hold(1000)
    rec.click(page.get_by_role("button", name="Reverse"), 600, 700)
    dlg = page.get_by_role("dialog")
    rec.type(dlg.locator("textarea"), "Customer dispute (demo)", 40)
    rec.click(dlg.get_by_role("button", name="Reverse"), 500)
    page.get_by_text("Reversed").first.wait_for(timeout=40000)
    settle(page, 2500)
    rec.move(640, 520, 400)
    rec.scroll(700, 1400)
    rec.hold(2000)
    finish(rec, "13-reversal")


def s_palette(page) -> None:
    login(page)
    settle(page, 1200)
    rec = Recorder(page)
    rec.start()
    rec.hold(800)
    for term in ("ledg", "chaos", "theme"):
        page.keyboard.press("ControlOrMeta+k")
        rec.hold(700)
        page.keyboard.type(term, delay=110)
        rec.hold(600)
        page.keyboard.press("Enter")
        settle(page, 1400)
    rec.hold(800)
    finish(rec, "14-command-palette")


def s_notify_audit(page) -> None:
    login(page, "alice@finflow.local")
    settle(page, 1000)
    rec = Recorder(page)
    rec.start()
    rec.hold(800)
    rec.click(page.get_by_role("button", name="Notifications").first, 600, 1300)
    page.keyboard.press("Escape")
    page.goto(f"{BASE}/notifications")
    settle(page, 1200)
    rec.click(page.get_by_role("button", name="Mark as read").first, 600, 1200)
    end1 = rec.stop()
    first = list(rec.frames)
    page.evaluate("localStorage.removeItem('finflow.refresh')")
    login(page, "auditor@finflow.local")
    page.goto(f"{BASE}/audit")
    settle(page, 1200)
    rec.start()
    rec.hold(800)
    rec.click(page.get_by_role("combobox").first, 500)
    rec.click(page.get_by_role("option").nth(2), 400, 1200)
    rec.click(page.locator("tbody tr").first.locator("td").first, 600, 1500)
    rec.hold(1200)
    end2 = rec.stop()
    shift = end1 - rec.frames[0][0] + 0.05
    save_gif(first + [(t + shift, d) for t, d in rec.frames], end2 + shift, f"{OUT}/15-notifications-audit.gif")
    print("15-notifications-audit")


def s_settings(page) -> None:
    login(page)
    page.goto(f"{BASE}/admin/settings")
    settle(page, 1000)
    rec = Recorder(page)
    rec.start()
    rec.hold(900)
    rec.move(640, 520, 400)
    rec.scroll(300, 800)
    rec.hold(900)
    rec.scroll(-300, 600)
    rec.click(page.get_by_role("tab", name="Fraud thresholds"), 600, 1600)
    rec.move(640, 520, 400)
    rec.scroll(300, 800)
    rec.hold(1500)
    finish(rec, "16-admin-settings")


def s_register(page) -> None:
    page.goto(f"{BASE}/register")
    settle(page, 800)
    rec = Recorder(page)
    rec.start()
    rec.hold(700)
    rec.type(page.locator("#first_name"), "Zeynep", 50)
    rec.type(page.locator("#last_name"), "Demir", 50)
    rec.type(page.locator("#email"), f"zeynep.{int(time.time()) % 100000}@finflow.local", 30)
    rec.type(page.locator("#password"), "Demo!Pass2026x", 60)
    rec.type(page.locator("#confirm"), "Demo!Pass2026x", 30)
    rec.click(page.get_by_role("button", name="Create account"), 600)
    page.wait_for_url("**/dashboard", timeout=20000)
    settle(page, 1500)
    rec.click(page.locator("aside a[href='/accounts']"), 600, 1200)
    rec.hold(1500)
    finish(rec, "17-register")


def s_grafana(page) -> None:
    page.goto("http://localhost:13000/login")
    page.get_by_placeholder("email or username").fill("admin")
    page.get_by_placeholder("password").fill("finflow-grafana-local")
    page.get_by_role("button", name="Log in").click()
    page.wait_for_timeout(2000)
    page.goto("http://localhost:13000/d/finflow-overview?orgId=1&from=now-1h&to=now&kiosk")
    page.wait_for_timeout(4000)
    rec = Recorder(page)
    rec.start()
    rec.hold(1500)
    rec.move(640, 450, 400)
    for _ in range(3):
        rec.scroll(500, 1400)
        rec.hold(1200)
    finish(rec, "18-grafana")


def s_jaeger(page) -> None:
    page.goto("http://localhost:16686/search?service=gateway&limit=20&lookback=2h"
              "&operation=POST%20%2Fapi%2Fv1%2F%7Bpath%3Apath%7D")
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="Find Traces").click()
    page.wait_for_timeout(2500)
    rec = Recorder(page)
    rec.start()
    rec.hold(1200)
    rec.click(page.locator(".ResultItemTitle, [class*='ResultItemTitle']").first, 700)
    page.wait_for_timeout(3000)
    rec.move(640, 450, 400)
    rec.scroll(400, 1200)
    rec.hold(1500)
    finish(rec, "19-jaeger-trace")


def s_swagger(page) -> None:
    page.goto("http://localhost:8800/api/v1/docs")
    page.locator(".opblock-summary").filter(has_text="/payments/transfers").first.wait_for(timeout=30000)
    page.wait_for_timeout(1500)
    rec = Recorder(page)
    rec.start()
    rec.hold(1200)
    rec.move(640, 450, 400)
    rec.scroll(600, 1500)
    rec.click(page.locator(".opblock-summary").filter(has_text="/payments/transfers").first, 700, 1500)
    rec.scroll(450, 1200)
    rec.hold(2000)
    finish(rec, "20-api-docs")


def s_fx_transfer(page) -> None:
    """Alice (USD) pays Emre's EUR account by account number: quote, countdown, converted amount, FX ledger."""
    tok = token("admin@finflow.local")
    emre = token("emre@finflow.local")
    eur = next(a for a in api("GET", "/accounts?page_size=50", None, emre)["items"]
               if a["currency"] == "EUR" and a["account_type"] == "CHECKING")
    force_approve(tok)
    try:
        login(page, "alice@finflow.local")
        page.goto(f"{BASE}/transfer")
        settle(page)
        rec = Recorder(page)
        rec.start()
        rec.hold(600)
        rec.click(page.get_by_role("combobox").first)
        rec.click(page.get_by_role("option").filter(has_text="Main"), 350)
        rec.type(page.get_by_placeholder("FF12 3456 7890 1234 56"), eur["account_number"], 25)
        page.get_by_text("Different currency").first.wait_for(timeout=10000)
        rec.hold(700)
        rec.type(page.get_by_label("Amount (USD)"), "250.00", 90)
        page.get_by_text("Recipient gets").wait_for(timeout=10000)
        rec.move_to(page.get_by_text("Recipient gets"), 500)
        rec.hold(2200)
        rec.type(page.get_by_label("Description"), "Birthday gift / Doğum günü", 35)
        rec.click(page.get_by_role("button", name="Send transfer"), 500)
        page.wait_for_url("**/payments/**")
        page.get_by_text("Completed").first.wait_for(timeout=30000)
        settle(page, 2000)
        rec.move_to(page.get_by_text("Recipient gets").first, 500)
        rec.hold(1200)
        rec.scroll(500, 1200)
        rec.hold(1800)
        finish(rec, "21-fx-transfer")
    finally:
        force_approve(tok, on=False)


def s_fx_admin(page) -> None:
    """Admin moves the EUR rate and runs a revaluation: the FX position's unrealised P&L is booked."""
    tok = token("admin@finflow.local")
    login(page)
    page.goto(f"{BASE}/admin/settings?tab=fx")
    settle(page, 1500)
    rec = Recorder(page)
    try:
        rec.start()
        rec.hold(1200)
        rate = page.get_by_label("Per 1 USD EUR")
        rec.type(rate, "0.95", 120)
        rec.click(rate.locator("xpath=ancestor::tr").get_by_role("button", name="Save"), 500, 1500)
        rec.move(640, 520, 400)
        rec.scroll(380, 900)
        rec.hold(1200)
        rec.click(page.get_by_role("button", name="Run revaluation"), 600, 2200)
        rec.scroll(300, 800)
        rec.hold(2000)
        finish(rec, "22-fx-revaluation")
    finally:  # leave the demo rates as they were / demo kurlarını eski haline getir
        req = urllib.request.Request(f"{API}/payments/fx/rates/EUR", method="PUT",
                                     data=json.dumps({"mid_rate": "0.92"}).encode())
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {tok}")
        urllib.request.urlopen(req, timeout=20)


SCENES = {k[2:]: v for k, v in dict(globals()).items() if k.startswith("s_")}

if __name__ == "__main__":
    Path(OUT).mkdir(parents=True, exist_ok=True)
    for name in sys.argv[1:] or SCENES:
        with browser() as pg:
            SCENES[name](pg)
