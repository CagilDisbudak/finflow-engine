"""Seed synthetic demo data through the public API (never touches databases directly).

Sentetik demo verisini herkese açık API üzerinden yükler (veritabanlarına doğrudan dokunmaz).

* All customers, accounts and payments are synthetic. / Tüm müşteriler, hesaplar ve ödemeler sentetiktir.
* Every money movement uses a deterministic Idempotency-Key, so running the seed twice (within the
  idempotency retention window) does not move money twice. / Deterministik Idempotency-Key kullanılır;
  betik iki kez çalışsa bile para iki kez hareket etmez.
"""

from __future__ import annotations

import os
import sys
import time
import zlib
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8800").rstrip("/")
PASSWORD = os.environ.get("DEMO_USER_PASSWORD")
API = f"{GATEWAY}/api/v1"
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "REVERSED"}

CUSTOMERS = [
    ("alice", "Alice", "Morgan", "en"),
    ("bob", "Bob", "Lee", "en"),
    ("carol", "Carol", "Diaz", "en"),
    ("deniz", "Deniz", "Yılmaz", "tr"),
    ("emre", "Emre", "Kaya", "tr"),
]


def log(msg: str) -> None:
    print(f"[seed] {msg}", flush=True)


def wait_for_gateway(client: httpx.Client, timeout: float = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if client.get(f"{API}/system/info").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(3)
    raise SystemExit("gateway not reachable")


def login_or_register(client: httpx.Client, handle: str, first: str, last: str, lang: str) -> dict[str, Any]:
    email = f"{handle}@finflow.local"
    r = client.post(f"{API}/auth/login", json={"email": email, "password": PASSWORD})
    if r.status_code != 200:
        r = client.post(
            f"{API}/auth/register",
            json={
                "email": email,
                "password": PASSWORD,
                "first_name": first,
                "last_name": last,
                "phone": "+90555" + str(zlib.crc32(handle.encode()) % 10_000_000).zfill(7),
                "preferred_language": lang,
            },
        )
        if r.status_code not in (200, 201):
            raise SystemExit(f"cannot register {email}: {r.status_code} {r.text}")
    body = r.json()
    return {"email": email, "token": body["tokens"]["access"], "user": body["user"]}


def auth(user: dict[str, Any], key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {user['token']}"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def ensure_account(
    client: httpx.Client, user: dict[str, Any], account_type: str, currency: str, nickname: str
) -> dict[str, Any]:
    r = client.get(f"{API}/accounts", headers=auth(user), params={"page_size": 100})
    r.raise_for_status()
    for acc in r.json()["items"]:
        if acc["account_type"] == account_type and acc["currency"] == currency and acc["status"] == "ACTIVE":
            return acc
    r = client.post(
        f"{API}/accounts",
        headers=auth(user),
        json={"account_type": account_type, "currency": currency, "nickname": nickname},
    )
    r.raise_for_status()
    return r.json()


def money(client: httpx.Client, user: dict[str, Any], path: str, key: str, body: dict[str, Any]) -> str | None:
    for attempt in range(5):
        r = client.post(f"{API}/payments/{path}", headers=auth(user, f"seed-{key}"), json=body)
        if r.status_code == 202:
            return r.json()["id"]
        if r.status_code in (429, 503):
            time.sleep(2 * (attempt + 1))
            continue
        log(f"  ! {path} {key}: {r.status_code} {r.text[:200]}")
        return None
    return None


def wait_terminal(client: httpx.Client, user: dict[str, Any], payment_ids: list[str], timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    statuses: dict[str, str] = {}
    pending = [p for p in payment_ids if p]
    while pending and time.time() < deadline:
        for pid in list(pending):
            r = client.get(f"{API}/payments/{pid}", headers=auth(user))
            if r.status_code == 200:
                statuses[pid] = r.json()["status"]
                if statuses[pid] in TERMINAL or statuses[pid] == "FRAUD_CHECK":
                    pending.remove(pid)
        time.sleep(1.5)
    return statuses


def main() -> int:
    if not PASSWORD:
        print("DEMO_USER_PASSWORD is required", file=sys.stderr)
        return 2
    with httpx.Client(timeout=20) as client:
        wait_for_gateway(client)
        log("gateway ready / gateway hazır")
        users = {h: login_or_register(client, h, first, last, lang) for h, first, last, lang in CUSTOMERS}
        log(f"customers: {', '.join(users)}")

        acc: dict[str, dict[str, Any]] = {}
        for h in ("alice", "bob", "carol"):
            acc[f"{h}.checking"] = ensure_account(client, users[h], "CHECKING", "USD", "Main")
            acc[f"{h}.wallet"] = ensure_account(client, users[h], "WALLET", "USD", "Wallet")
        acc["alice.savings"] = ensure_account(client, users["alice"], "SAVINGS", "USD", "Savings")
        acc["deniz.checking"] = ensure_account(client, users["deniz"], "CHECKING", "TRY", "Vadesiz")
        acc["deniz.wallet"] = ensure_account(client, users["deniz"], "WALLET", "TRY", "Cüzdan")
        acc["emre.checking"] = ensure_account(client, users["emre"], "CHECKING", "EUR", "Vadesiz")
        acc["emre.savings"] = ensure_account(client, users["emre"], "SAVINGS", "EUR", "Birikim")
        log(f"accounts ready: {len(acc)}")
        time.sleep(3)  # let account.created propagate to ledger/payment projections

        deposits = [
            ("alice", "alice.checking", "5000.00", "USD"),
            ("bob", "bob.checking", "3000.00", "USD"),
            ("carol", "carol.checking", "1500.00", "USD"),
            ("deniz", "deniz.checking", "25000.00", "TRY"),
            ("emre", "emre.checking", "4000.00", "EUR"),
        ]
        ids = {}
        for h, a, amount, cur in deposits:
            ids[h] = money(
                client,
                users[h],
                "deposits",
                f"deposit-{a}",
                {
                    "account_id": acc[a]["id"],
                    "amount": amount,
                    "currency": cur,
                    "description": "Initial simulated deposit / İlk simüle para yatırma",
                },
            )
        for h, pid in ids.items():
            log(f"deposit {h}: {wait_terminal(client, users[h], [pid]).get(pid)}")

        flows = [
            (
                "alice",
                "transfers",
                "alice-to-bob-rent",
                {
                    "source_account_id": acc["alice.checking"]["id"],
                    "destination_account_id": acc["bob.checking"]["id"],
                    "amount": "250.00",
                    "currency": "USD",
                    "description": "Rent share / Kira payı",
                },
            ),
            (
                "alice",
                "transfers",
                "alice-to-wallet",
                {
                    "source_account_id": acc["alice.checking"]["id"],
                    "destination_account_id": acc["alice.wallet"]["id"],
                    "amount": "300.00",
                    "currency": "USD",
                    "description": "Top up wallet / Cüzdan yükleme",
                },
            ),
            (
                "alice",
                "transfers",
                "alice-to-savings",
                {
                    "source_account_id": acc["alice.checking"]["id"],
                    "destination_account_id": acc["alice.savings"]["id"],
                    "amount": "1000.00",
                    "currency": "USD",
                    "description": "Monthly savings / Aylık birikim",
                },
            ),
            (
                "bob",
                "transfers",
                "bob-to-carol-dinner",
                {
                    "source_account_id": acc["bob.checking"]["id"],
                    "destination_account_id": acc["carol.checking"]["id"],
                    "amount": "75.50",
                    "currency": "USD",
                    "description": "Dinner / Akşam yemeği",
                },
            ),
            (
                "deniz",
                "transfers",
                "deniz-to-wallet",
                {
                    "source_account_id": acc["deniz.checking"]["id"],
                    "destination_account_id": acc["deniz.wallet"]["id"],
                    "amount": "1500.00",
                    "currency": "TRY",
                    "description": "Cüzdan yükleme",
                },
            ),
            (
                "emre",
                "transfers",
                "emre-to-savings",
                {
                    "source_account_id": acc["emre.checking"]["id"],
                    "destination_account_id": acc["emre.savings"]["id"],
                    "amount": "500.00",
                    "currency": "EUR",
                    "description": "Birikim",
                },
            ),
            (
                "emre",
                "withdrawals",
                "emre-atm",
                {
                    "account_id": acc["emre.checking"]["id"],
                    "amount": "120.00",
                    "currency": "EUR",
                    "description": "Simulated ATM withdrawal / Simüle ATM",
                },
            ),
        ]
        flow_ids = [(h, money(client, users[h], path, key, body)) for h, path, key, body in flows]
        for h, pid in flow_ids:
            if pid:
                log(f"{h} {pid[:8]}: {wait_terminal(client, users[h], [pid]).get(pid)}")

        # Cross-currency transfer with an FX quote (USD → EUR). / Kur teklifli dövizli transfer.
        fx_quote = client.post(f"{API}/payments/fx/quotes", headers=auth(users["alice"]),
                               json={"source_currency": "USD", "destination_currency": "EUR", "amount": "150.00"})
        if fx_quote.status_code == 201:
            r = client.post(f"{API}/payments/transfers", headers=auth(users["alice"], "seed-alice-to-emre-fx"), json={
                "source_account_id": acc["alice.checking"]["id"], "destination_account_id": acc["emre.checking"]["id"],
                "amount": "150.00", "currency": "USD", "fx_quote_id": fx_quote.json()["id"],
                "description": "Cross-currency gift / Dövizli hediye",
            })
            if r.status_code == 202:
                fx_pid = r.json()["id"]
                log(f"fx USD→EUR {fx_pid[:8]}: {wait_terminal(client, users['alice'], [fx_pid]).get(fx_pid)}")
            elif r.status_code == 409:
                log("fx USD→EUR: already seeded / zaten yüklendi")
            else:
                log(f"  ! fx transfer: {r.status_code} {r.text[:200]}")
        else:
            log(f"  ! fx quote: {fx_quote.status_code} {fx_quote.text[:200]}")

        wallet_pid = money(
            client,
            users["alice"],
            "transfers",
            "alice-wallet-to-bob-wallet",
            {
                "source_account_id": acc["alice.wallet"]["id"],
                "destination_account_id": acc["bob.wallet"]["id"],
                "amount": "40.00",
                "currency": "USD",
                "description": "Coffee split / Kahve",
            },
        )
        log(f"wallet→wallet: {wait_terminal(client, users['alice'], [wallet_pid]).get(wallet_pid)}")

        # Fraud & failure scenarios / Dolandırıcılık ve hata senaryoları
        fail_pid = money(
            client,
            users["carol"],
            "withdrawals",
            "carol-overdraw",
            {
                "account_id": acc["carol.checking"]["id"],
                "amount": "2000.00",
                "currency": "USD",
                "description": "Insufficient funds demo / Yetersiz bakiye örneği",
            },
        )
        log(f"insufficient funds: {wait_terminal(client, users['carol'], [fail_pid]).get(fail_pid)}")
        big_pid = money(
            client,
            users["carol"],
            "transfers",
            "carol-large-new-beneficiary",
            {
                "source_account_id": acc["carol.checking"]["id"],
                "destination_account_id": acc["bob.wallet"]["id"],
                "amount": "1450.00",
                "currency": "USD",
                "description": "Unusually large transfer / Olağandışı büyük transfer",
            },
        )
        log(f"large transfer: {wait_terminal(client, users['carol'], [big_pid]).get(big_pid)}")
        velocity = [
            money(
                client,
                users["emre"],
                "transfers",
                f"emre-velocity-{i}",
                {
                    "source_account_id": acc["emre.checking"]["id"],
                    "destination_account_id": acc["emre.savings"]["id"],
                    "amount": f"{10 + i}.00",
                    "currency": "EUR",
                    "description": f"Rapid transfer {i}",
                },
            )
            for i in range(7)
        ]
        log(f"velocity burst: {sorted(set(wait_terminal(client, users['emre'], velocity).values()))}")

        scheduled_for = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
        sched = money(
            client,
            users["bob"],
            "transfers",
            "bob-scheduled-utilities",
            {
                "source_account_id": acc["bob.checking"]["id"],
                "destination_account_id": acc["alice.checking"]["id"],
                "amount": "60.00",
                "currency": "USD",
                "description": "Scheduled utilities / Zamanlanmış fatura",
                "scheduled_for": scheduled_for,
            },
        )
        log(f"scheduled transfer {sched and sched[:8]} for {scheduled_for}")

        log("done. Demo logins / Demo girişleri (password = DEMO_USER_PASSWORD):")
        for h in users:
            log(f"  customer: {h}@finflow.local")
        for staff in ("admin", "operator", "analyst", "auditor"):
            log(f"  staff:    {staff}@finflow.local")
    return 0


if __name__ == "__main__":
    sys.exit(main())
