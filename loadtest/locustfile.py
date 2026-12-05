"""FinFlow load test (Locust). / FinFlow yük testi.

Run against the compose stack with rate limiting disabled for the gateway:
    RATE_LIMIT_ENABLED=false docker compose up -d gateway
    make load-100   # or load-500 / load-1000

Each virtual user registers a synthetic customer, opens two USD accounts, funds one with a simulated
deposit and then mixes: balance queries, transaction history, transfers, status polling and
deliberate duplicate retries (same Idempotency-Key) whose responses must reference the same payment.
Her sanal kullanıcı sentetik bir müşteri oluşturur ve karışık işlemler yapar; aynı Idempotency-Key ile
yapılan tekrarlar aynı ödemeyi döndürmelidir (aksi halde hata sayılır).
"""

from __future__ import annotations

import os
import random
import time
import uuid

from locust import HttpUser, between, events, task

PASSWORD = os.getenv("LOAD_USER_PASSWORD", "Load!Test-2026x")
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "REVERSED"}


class Customer(HttpUser):
    wait_time = between(0.5, 2.0)
    token: str | None = None

    def on_start(self) -> None:
        email = f"load-{uuid.uuid4().hex[:12]}@finflow.local"
        r = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": PASSWORD,
                "first_name": "Load",
                "last_name": "Tester",
                "phone": "+900000000000",
                "preferred_language": "en",
            },
            name="auth.register",
        )
        self.accounts: list[str] = []
        self.payments: list[str] = []
        if r.status_code != 201:
            return
        self.token = r.json()["tokens"]["access"]
        self.headers = {"Authorization": f"Bearer {self.token}"}
        for _ in range(2):
            a = self.client.post(
                "/api/v1/accounts",
                json={"account_type": "CHECKING", "currency": "USD"},
                headers=self.headers,
                name="accounts.create",
            )
            if a.status_code == 201:
                self.accounts.append(a.json()["id"])
        if self.accounts:
            self._post_money(
                "/api/v1/payments/deposits",
                {
                    "account_id": self.accounts[0],
                    "amount": "10000.00",
                    "currency": "USD",
                    "description": "load test funding",
                },
                "payments.deposit",
            )

    def _post_money(self, path: str, body: dict, name: str, key: str | None = None):
        headers = {**self.headers, "Idempotency-Key": key or uuid.uuid4().hex}
        r = self.client.post(path, json=body, headers=headers, name=name)
        if r.status_code == 202:
            self.payments.append(r.json()["id"])
        return r

    @task(5)
    def balance(self) -> None:
        if self.token and self.accounts:
            self.client.get(
                f"/api/v1/accounts/{random.choice(self.accounts)}/balance",
                headers=self.headers,
                name="accounts.balance",
            )

    @task(3)
    def history(self) -> None:
        if self.token:
            self.client.get("/api/v1/payments?page_size=20", headers=self.headers, name="payments.list")

    @task(2)
    def transfer(self) -> None:
        if self.token and len(self.accounts) == 2:
            src, dst = random.sample(self.accounts, 2)
            self._post_money(
                "/api/v1/payments/transfers",
                {
                    "source_account_id": src,
                    "destination_account_id": dst,
                    "amount": f"{random.randint(1, 50)}.00",
                    "currency": "USD",
                },
                "payments.transfer",
            )

    @task(1)
    def duplicate_retry(self) -> None:
        """Same key twice → must return the same payment id. / Aynı anahtar → aynı ödeme."""
        if not (self.token and len(self.accounts) == 2):
            return
        key = uuid.uuid4().hex
        body = {
            "source_account_id": self.accounts[0],
            "destination_account_id": self.accounts[1],
            "amount": "1.00",
            "currency": "USD",
        }
        first = self._post_money("/api/v1/payments/transfers", body, "payments.transfer.first", key)
        headers = {**self.headers, "Idempotency-Key": key}
        with self.client.post(
            "/api/v1/payments/transfers",
            json=body,
            headers=headers,
            name="payments.transfer.duplicate",
            catch_response=True,
        ) as second:
            if first.status_code != 202:
                second.success()  # nothing to compare against / karşılaştırılacak ilk yanıt yok
            elif second.status_code != 202:
                second.failure(f"duplicate retry not served (HTTP {second.status_code}) / tekrar yanıtlanamadı")
            elif second.json()["id"] != first.json()["id"]:
                second.failure("CORRECTNESS: duplicate retry returned a different payment / farklı ödeme döndü")
            elif second.headers.get("Idempotent-Replayed") != "true":
                second.failure("missing Idempotent-Replayed header")
            else:
                second.success()

    @task(2)
    def poll_status(self) -> None:
        if self.token and self.payments:
            pid = random.choice(self.payments[-10:])
            r = self.client.get(f"/api/v1/payments/{pid}", headers=self.headers, name="payments.get")
            if r.status_code == 200 and r.json().get("status") in TERMINAL:
                self.payments.remove(pid)


def _admin_fault(method: str) -> None:
    """Optionally force fraud APPROVE during the run so every transfer exercises the full saga.

    İsteğe bağlı: tüm transferler tam sagayı çalıştırsın diye dolandırıcılık kararını APPROVE'a zorlar.
    Synthetic users firing a transfer every few seconds otherwise trip the velocity rule (by design).
    """
    email, password = os.getenv("LOAD_ADMIN_EMAIL"), os.getenv("LOAD_ADMIN_PASSWORD")
    host = os.getenv("LOAD_GATEWAY_URL", "http://localhost:8800")
    if not (email and password):
        return
    import httpx

    token = httpx.post(f"{host}/api/v1/auth/login", json={"email": email, "password": password}, timeout=30).json()[
        "tokens"
    ]["access"]
    headers = {"Authorization": f"Bearer {token}"}
    if method == "set":
        httpx.post(
            f"{host}/api/v1/admin/simulations/faults",
            headers=headers,
            timeout=30,
            json={"service": "fraud", "fault": "force_fraud_decision", "value": "APPROVE", "ttl_seconds": 1800},
        )
    else:
        httpx.delete(
            f"{host}/api/v1/admin/simulations/faults",
            headers=headers,
            timeout=30,
            params={"service": "fraud", "fault": "force_fraud_decision"},
        )


@events.test_start.add_listener
def _start(environment, **_kwargs) -> None:
    _admin_fault("set")


@events.test_stop.add_listener
def _summary(environment, **_kwargs) -> None:
    _admin_fault("clear")
    stats = environment.stats.total
    print(
        f"\n[finflow] requests={stats.num_requests} failures={stats.num_failures} "
        f"rps={stats.total_rps:.1f} p95={stats.get_response_time_percentile(0.95)}ms "
        f"p99={stats.get_response_time_percentile(0.99)}ms at {time.strftime('%Y-%m-%dT%H:%M:%S')}"
    )
