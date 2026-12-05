"""In-process fake of the FinFlow upstream services used to execute simulation scenarios in tests.

Testlerde simülasyon senaryolarını çalıştırmak için FinFlow arka uç servislerinin süreç içi taklidi.

One ASGI app answers for every upstream; the service is derived from the ``Host`` header
(``payment.test`` → ``payment``). It mimics the public endpoints scenarios use, honours the chaos flags
through ``finflow_common.chaos.Chaos`` (read from the same Redis DB the gateway writes to) and runs a
simplified asynchronous saga with idempotent ledger postings and reservations.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from finflow_common.auth.principal import Principal
from finflow_common.auth.testing import make_token
from finflow_common.auth.tokens import TokenVerifier, bearer_token
from finflow_common.chaos import Chaos
from finflow_common.errors import ApiError, ErrorCode, error_body

SERVICES = ("identity", "account", "payment", "orchestrator", "ledger", "fraud", "notification", "reporting")
TWO = Decimal("0.01")


def fmt(value: Decimal) -> str:
    return str(value.quantize(TWO))


class FakeBank:
    def __init__(
        self,
        redis_client: Any,
        public_key: str,
        private_key: str,
        *,
        internal_token: str = "test-internal-token",
        step_delay: float = 0.002,
        restart_seconds: float = 0.2,
    ) -> None:
        self.chaos = {s: Chaos(s, client=redis_client, ttl_cache=0) for s in SERVICES}
        self.verifier = TokenVerifier(public_key=public_key)
        self.private_key = private_key
        self.internal_token = internal_token
        self.step_delay = step_delay
        self.restart_seconds = restart_seconds
        self.users: dict[str, dict[str, Any]] = {}
        self.accounts: dict[str, dict[str, Any]] = {}
        self.payments: dict[str, dict[str, Any]] = {}
        self.idempotency: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.entries: list[dict[str, Any]] = []
        self.sagas: dict[str, dict[str, Any]] = {}
        self.notifications: list[dict[str, Any]] = []
        self.outbox = {s: {"pending": 0, "published": 0} for s in SERVICES}
        self.down_until: dict[str, float] = {}
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.captured: set[str] = set()
        self.duplicates_skipped = 0
        self.min_available: Decimal | None = None
        self.tasks: set[asyncio.Task[None]] = set()
        # Misbehaviour switches for negative tests / Olumsuz testler için hatalı davranış anahtarları
        self.ignore_idempotency = False
        self.stall = False  # no payment progresses / hiçbir ödeme ilerlemez
        self.stall_transfers = False  # only transfers hang (setup deposits still complete)
        self.reject_first_deposits = 0
        self.api = self._build()

    # ------------------------------------------------------------------ ASGI wrapper with chaos
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.api(scope, receive, send)
            return
        host = dict(scope.get("headers") or []).get(b"host", b"").decode().split(":")[0]
        svc = host.split(".")[0]
        path = scope["path"]
        probe = path.startswith("/health") or path in ("/metrics", "/openapi.json")
        chaos = self.chaos.get(svc)
        if self.down_until.get(svc, 0) > time.monotonic():
            if path.startswith("/health"):
                await JSONResponse(
                    {"status": "degraded", "service": svc, "checks": {"process": "restarting"}}, status_code=503
                )(scope, receive, send)
                return
            raise httpx.ConnectError("connection refused (simulated restart)")
        if chaos and not probe and not path.startswith("/internal") and chaos.active("unavailable"):
            await JSONResponse(error_body("SERVICE_UNAVAILABLE", f"{svc} is unavailable (simulated)"), status_code=503)(
                scope, receive, send
            )
            return
        messages: list[Any] = []

        async def capture(message: Any) -> None:
            messages.append(message)

        await self.api(scope, receive, capture)
        if svc == "payment" and scope["method"] == "POST" and chaos and chaos.active("crash_after_commit"):
            # The work is committed; the process dies before answering. / İş kaydedildi, süreç yanıt vermeden ölür.
            self.down_until["payment"] = time.monotonic() + self.restart_seconds
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        if chaos and not probe:
            delay = chaos.value("delay_ms")
            if delay:
                await asyncio.sleep(int(delay) / 1000)
        for message in messages:
            await send(message)

    # ------------------------------------------------------------------ helpers
    def principal(self, authorization: str | None) -> Principal:
        return self.verifier.verify(bearer_token(authorization))

    def payment_view(self, p: dict[str, Any], history: bool = False) -> dict[str, Any]:
        view = {k: v for k, v in p.items() if k != "status_history"}
        view["amount"] = fmt(p["amount"])
        if history:
            view["status_history"] = list(p["status_history"])
        return view

    def visible(self, principal: Principal, p: dict[str, Any]) -> bool:
        if principal.is_staff:
            return True
        own = {a for a, acc in self.accounts.items() if acc["customer_id"] == str(principal.user_id)}
        return p["initiator_id"] == str(principal.user_id) or bool(
            own & {p.get("source_account_id"), p.get("destination_account_id")}
        )

    def transition(self, p: dict[str, Any], to: str, code: str | None = None, reason: str | None = None) -> None:
        p["status_history"].append(
            {
                "from_status": p["status"],
                "to_status": to,
                "reason_code": code,
                "reason": reason,
                "actor": "saga",
                "saga_step": None,
                "created_at": time.time(),
            }
        )
        p["status"] = to
        if to in ("COMPLETED", "FAILED"):
            p["completed_at"] = time.time()
        if code:
            p["failure_code"], p["failure_reason"] = code, reason

    async def publish(self, svc: str) -> None:
        if self.chaos[svc].active("fail_publish"):
            self.outbox[svc]["pending"] += 1
            while self.chaos[svc].active("fail_publish"):
                await asyncio.sleep(0.005)
            self.outbox[svc]["pending"] -= 1
        delay = self.chaos[svc].value("outbox_delay_ms")
        if delay:
            await asyncio.sleep(int(delay) / 1000)
        self.outbox[svc]["published"] += 2 if self.chaos[svc].active("duplicate_publish") else 1
        await asyncio.sleep(self.step_delay)

    def post_entry(
        self, payment_id: str, reference: str, entry_type: str, lines: list[tuple[str, str]], amount: Decimal
    ) -> None:
        """Idempotent by reference (INV-4). / Referansa göre idempotent."""
        if any(e["reference"] == reference for e in self.entries):
            self.duplicates_skipped += 1
            return
        self.entries.append(
            {
                "id": str(uuid.uuid4()),
                "reference": reference,
                "entry_type": entry_type,
                "payment_id": payment_id,
                "currency": "USD",
                "posted_at": time.time(),
                "lines": [
                    {"line_no": i + 1, "account_ref": ref, "direction": d, "amount": fmt(amount)}
                    for i, (ref, d) in enumerate(lines)
                ],
            }
        )

    def saga_step(self, pid: str, step: str, status: str = "SUCCEEDED") -> None:
        self.sagas[pid]["steps"].append({"step": step, "status": status})

    def track(self, account: dict[str, Any]) -> None:
        if self.min_available is None or account["available"] < self.min_available:
            self.min_available = account["available"]

    # ------------------------------------------------------------------ saga
    async def run_saga(self, pid: str) -> None:
        p = self.payments[pid]
        saga = self.sagas[pid]
        amount: Decimal = p["amount"]
        kind = p["payment_type"]
        src = self.accounts.get(p.get("source_account_id") or "")
        dst = self.accounts.get(p.get("destination_account_id") or "")
        await self.publish("payment")
        if self.stall or (self.stall_transfers and kind == "TRANSFER"):
            return
        self.transition(p, "VALIDATING")
        await self.publish("orchestrator")
        await self.publish("account")
        self.saga_step(pid, "VALIDATE_ACCOUNTS")
        self.transition(p, "FRAUD_CHECK")
        decision = (self.chaos["fraud"].value("force_fraud_decision") or "APPROVE").upper()
        await self.publish("fraud")
        if decision == "REJECT":
            self.saga_step(pid, "FRAUD_CHECK", "FAILED")
            self.transition(p, "FAILED", "FRAUD_REJECTED", "Rejected by fraud screening")
            saga["status"] = "FAILED"
            return
        self.saga_step(pid, "FRAUD_CHECK")
        if kind != "DEPOSIT":
            assert src is not None
            async with self.locks[src["id"]]:
                if src["available"] < amount:
                    self.saga_step(pid, "RESERVE_FUNDS", "FAILED")
                    self.transition(p, "FAILED", "INSUFFICIENT_FUNDS", "Insufficient available balance")
                    saga["status"] = "FAILED"
                    return
                src["available"] -= amount
                src["reserved"] += amount
                self.track(src)
            await self.publish("account")
            self.saga_step(pid, "RESERVE_FUNDS")
            self.transition(p, "FUNDS_RESERVED")
        self.transition(p, "PROCESSING")
        await self.publish("orchestrator")
        while self.chaos["ledger"].active("unavailable"):
            await asyncio.sleep(0.005)  # the ledger consumer keeps retrying / defter tüketicisi denemeye devam eder
        cash = "SYSTEM:CASH:USD"
        lines = {
            "TRANSFER": [(p.get("source_account_id"), "DEBIT"), (p.get("destination_account_id"), "CREDIT")],
            "DEPOSIT": [(cash, "DEBIT"), (p.get("destination_account_id"), "CREDIT")],
            "WITHDRAWAL": [(p.get("source_account_id"), "DEBIT"), (cash, "CREDIT")],
        }[kind]
        copies = (
            2
            if (
                self.chaos["ledger"].active("duplicate_publish")
                or self.chaos["orchestrator"].active("duplicate_publish")
            )
            else 1
        )
        for _ in range(copies):
            self.post_entry(pid, f"PAY-{pid}", kind, lines, amount)
        await self.publish("ledger")
        self.saga_step(pid, "POST_LEDGER")
        if kind != "DEPOSIT" and self.chaos["account"].active("fail_capture"):
            assert src is not None
            self.saga_step(pid, "CAPTURE_FUNDS", "FAILED")
            self.post_entry(
                pid, f"REV-{pid}", "REVERSAL", [(r, "CREDIT" if d == "DEBIT" else "DEBIT") for r, d in lines], amount
            )
            self.saga_step(pid, "POST_LEDGER", "COMPENSATED")
            async with self.locks[src["id"]]:
                src["reserved"] -= amount
                src["available"] += amount
            self.saga_step(pid, "RESERVE_FUNDS", "COMPENSATED")
            self.transition(p, "FAILED", "CAPTURE_FAILED", "Capture failed; saga compensated")
            saga["status"] = "FAILED"
            return
        copies = 2 if self.chaos["account"].active("duplicate_publish") else 1
        for _ in range(copies):
            if pid in self.captured:  # natural key operation_id / doğal anahtar
                self.duplicates_skipped += 1
                continue
            self.captured.add(pid)
            if src is not None:
                async with self.locks[src["id"]]:
                    src["reserved"] -= amount
            if dst is not None and kind != "WITHDRAWAL":
                async with self.locks[dst["id"]]:
                    dst["available"] += amount
        await self.publish("account")
        self.saga_step(pid, "CAPTURE_FUNDS" if kind != "DEPOSIT" else "CREDIT_FUNDS")
        p["ledger_reference"] = f"PAY-{pid}"
        self.transition(p, "COMPLETED")
        saga["status"] = "COMPLETED"
        if not self.chaos["notification"].active("fail_processing"):
            self.notifications.append(
                {
                    "id": str(uuid.uuid4()),
                    "payment_id": pid,
                    "customer_id": p["initiator_id"],
                    "template": "payment.completed",
                }
            )

    # ------------------------------------------------------------------ FastAPI app
    def _build(self) -> FastAPI:  # noqa: C901 - one place for all fake endpoints
        app = FastAPI()
        bank = self

        @app.exception_handler(ApiError)
        async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
            return JSONResponse(exc.to_body(), status_code=exc.status)

        @app.get("/health/ready")
        async def ready(request: Request) -> dict[str, Any]:
            svc = (request.url.hostname or "").split(".")[0]
            return {"status": "ok", "service": f"{svc}-service", "checks": {"database": "ok"}}

        @app.get("/internal/v1/outbox/stats")
        async def outbox_stats(request: Request, x_internal_token: str | None = Header(None)) -> dict[str, Any]:
            if x_internal_token != bank.internal_token:
                raise ApiError(ErrorCode.PERMISSION_DENIED, "Invalid internal token")
            svc = (request.url.hostname or "").split(".")[0]
            stats = bank.outbox.get(svc, {"pending": 0, "published": 0})
            return {
                "service": f"{svc}-service",
                "pending": stats["pending"],
                "failed": 0,
                "published": stats["published"],
                "oldest_pending_age_seconds": 0 if not stats["pending"] else 1,
            }

        @app.post("/api/v1/auth/register", status_code=201)
        async def register(body: dict[str, Any]) -> dict[str, Any]:
            password = body.get("password", "")
            strong = (
                len(password) >= 10
                and any(c.isupper() for c in password)
                and any(c.islower() for c in password)
                and any(c.isdigit() for c in password)
                and any(not c.isalnum() for c in password)
            )
            if not strong or "@" not in body.get("email", ""):
                raise ApiError(ErrorCode.VALIDATION_ERROR, "weak password or invalid email")
            user_id = str(uuid.uuid4())
            bank.users[user_id] = {"id": user_id, "email": body["email"], "role": "CUSTOMER"}
            access = make_token(user_id, "CUSTOMER", email=body["email"], private_key=bank.private_key)
            return {
                "user": {**bank.users[user_id], "first_name": body.get("first_name")},
                "tokens": {"access": access, "refresh": "r", "token_type": "Bearer", "expires_in": 900},
            }

        @app.post("/api/v1/accounts", status_code=201)
        async def create_account(body: dict[str, Any], authorization: str | None = Header(None)) -> dict[str, Any]:
            principal = bank.principal(authorization)
            account_id = str(uuid.uuid4())
            bank.accounts[account_id] = {
                "id": account_id,
                "customer_id": str(principal.user_id),
                "currency": body.get("currency", "USD"),
                "available": Decimal("0"),
                "reserved": Decimal("0"),
                "deposit_attempts": 0,
            }
            return {
                "id": account_id,
                "customer_id": str(principal.user_id),
                "currency": "USD",
                "available_balance": "0.00",
                "reserved_balance": "0.00",
                "status": "ACTIVE",
            }

        @app.get("/api/v1/accounts/{account_id}/balance")
        async def balance(account_id: str, authorization: str | None = Header(None)) -> dict[str, Any]:
            principal = bank.principal(authorization)
            acc = bank.accounts.get(account_id)
            if acc is None or not principal.can_access_customer(acc["customer_id"]):
                raise ApiError(ErrorCode.NOT_FOUND, "Account not found")
            return {
                "account_id": account_id,
                "currency": "USD",
                "available_balance": fmt(acc["available"]),
                "reserved_balance": fmt(acc["reserved"]),
                "total_balance": fmt(acc["available"] + acc["reserved"]),
            }

        @app.post("/api/v1/payments/{kind}")
        async def create_payment(
            kind: str,
            request: Request,
            authorization: str | None = Header(None),
            idempotency_key: str | None = Header(None),
        ) -> JSONResponse:
            principal = bank.principal(authorization)
            if not idempotency_key:
                raise ApiError(ErrorCode.IDEMPOTENCY_KEY_REQUIRED, "Idempotency-Key header is required")
            raw = await request.body()
            body = json.loads(raw)
            fingerprint = hashlib.sha256(raw).hexdigest()
            scope = (str(principal.user_id), kind, idempotency_key)
            stored = bank.idempotency.get(scope)
            if stored and not bank.ignore_idempotency:
                if stored["fingerprint"] != fingerprint:
                    raise ApiError(ErrorCode.IDEMPOTENCY_KEY_REUSED, "Key reused with a different body")
                return JSONResponse(
                    stored["body"], status_code=stored["status"], headers={"Idempotent-Replayed": "true"}
                )
            payment_type = {"transfers": "TRANSFER", "deposits": "DEPOSIT", "withdrawals": "WITHDRAWAL"}[kind]
            source = body.get("source_account_id") or (body.get("account_id") if kind == "withdrawals" else None)
            destination = body.get("destination_account_id") or (body.get("account_id") if kind == "deposits" else None)
            for acc_id in filter(None, (source, destination)):
                if acc_id not in bank.accounts:
                    raise ApiError(ErrorCode.NOT_FOUND, "Account not found")
            if kind == "deposits":
                acc = bank.accounts[destination]
                acc["deposit_attempts"] += 1
                if acc["deposit_attempts"] <= bank.reject_first_deposits:
                    raise ApiError(ErrorCode.NOT_FOUND, "Account not found (directory lag)")
            pid = str(uuid.uuid4())
            payment = {
                "id": pid,
                "payment_type": payment_type,
                "status": "CREATED",
                "initiator_id": str(principal.user_id),
                "source_account_id": source,
                "destination_account_id": destination,
                "amount": Decimal(body["amount"]),
                "currency": "USD",
                "description": body.get("description"),
                "ledger_reference": None,
                "failure_code": None,
                "failure_reason": None,
                "created_at": time.time(),
                "completed_at": None,
                "status_history": [
                    {
                        "from_status": None,
                        "to_status": "CREATED",
                        "reason_code": None,
                        "reason": None,
                        "actor": f"customer:{principal.user_id}",
                        "saga_step": None,
                        "created_at": time.time(),
                    }
                ],
            }
            bank.payments[pid] = payment
            bank.sagas[pid] = {
                "id": str(uuid.uuid4()),
                "payment_id": pid,
                "saga_type": payment_type,
                "status": "RUNNING",
                "steps": [],
            }
            response_body = bank.payment_view(payment)
            bank.idempotency[scope] = {"fingerprint": fingerprint, "status": 202, "body": response_body}
            task = asyncio.create_task(bank.run_saga(pid))
            bank.tasks.add(task)
            task.add_done_callback(bank.tasks.discard)
            return JSONResponse(response_body, status_code=202)

        @app.get("/api/v1/payments")
        async def list_payments(
            authorization: str | None = Header(None), account_id: str | None = None, payment_type: str | None = None
        ) -> dict[str, Any]:
            principal = bank.principal(authorization)
            items = [
                bank.payment_view(p)
                for p in bank.payments.values()
                if bank.visible(principal, p)
                and (account_id is None or account_id in (p["source_account_id"], p["destination_account_id"]))
                and (payment_type is None or p["payment_type"] == payment_type)
            ]
            return {"items": items, "page": 1, "page_size": 100, "total": len(items), "total_pages": 1}

        @app.get("/api/v1/payments/{payment_id}")
        async def get_payment(payment_id: str, authorization: str | None = Header(None)) -> dict[str, Any]:
            principal = bank.principal(authorization)
            p = bank.payments.get(payment_id)
            if p is None or not bank.visible(principal, p):
                raise ApiError(ErrorCode.NOT_FOUND, "Payment not found")
            return bank.payment_view(p, history=True)

        @app.get("/api/v1/ledger/entries")
        async def entries(
            authorization: str | None = Header(None),
            payment_id: str | None = None,
            reference: str | None = None,
            account_id: str | None = None,
        ) -> dict[str, Any]:
            principal = bank.principal(authorization)
            if not principal.is_staff:
                raise ApiError(ErrorCode.PERMISSION_DENIED, "staff only in the fake")
            items = [
                e
                for e in bank.entries
                if (payment_id is None or e["payment_id"] == payment_id)
                and (reference is None or e["reference"] == reference)
                and (account_id is None or any(line["account_ref"] == account_id for line in e["lines"]))
            ]
            return {"items": items, "page": 1, "page_size": 100, "total": len(items), "total_pages": 1}

        @app.get("/api/v1/ledger/trial-balance")
        async def trial_balance(authorization: str | None = Header(None)) -> dict[str, Any]:
            principal = bank.principal(authorization)
            if not principal.is_staff:
                raise ApiError(ErrorCode.PERMISSION_DENIED, "staff only")
            debits = sum(
                (Decimal(line["amount"]) for e in bank.entries for line in e["lines"] if line["direction"] == "DEBIT"),
                Decimal("0"),
            )
            credits = sum(
                (Decimal(line["amount"]) for e in bank.entries for line in e["lines"] if line["direction"] == "CREDIT"),
                Decimal("0"),
            )
            return {
                "currencies": [
                    {
                        "currency": "USD",
                        "total_debits": fmt(debits),
                        "total_credits": fmt(credits),
                        "difference": fmt(debits - credits),
                        "balanced": debits == credits,
                    }
                ],
                "all_balanced": debits == credits,
                "entry_count": len(bank.entries),
            }

        @app.get("/api/v1/sagas/{payment_id}")
        async def saga(payment_id: str, authorization: str | None = Header(None)) -> dict[str, Any]:
            bank.principal(authorization)
            s = bank.sagas.get(payment_id)
            if s is None:
                raise ApiError(ErrorCode.NOT_FOUND, "Saga not found")
            return {"items": [s]}

        return app
