"""Scenario execution context: bilingual step log, verification checks and platform helpers.

Senaryo yürütme bağlamı: iki dilli adım günlüğü, doğrulama kontrolleri ve platform yardımcıları.

Every helper talks to the gateway's public API (``SimulationClient``):
* staff calls (faults, trial balance, ledger entries, sagas, system health/outbox) use the ADMIN's token
  taken from the request that started the run (kept in memory only, never stored);
* customer calls use freshly registered synthetic customers (``sim-<uuid>@finflow.local``).
Tüm yardımcılar gateway'in herkese açık API'sini kullanır: personel çağrıları çalıştırmayı başlatan
ADMIN'in tokenıyla (yalnızca bellekte tutulur), müşteri çağrıları yeni kaydedilen sentetik müşterilerle yapılır.

Step status values / Adım durumları: ``INFO``, ``SUCCESS``, ``WARNING``, ``ERROR``.
"""

from __future__ import annotations

import asyncio
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from finflow_common.logging import get_logger

from gateway_service.simulations.client import ApiResult, ClientTimeout, SimulationClient, TransportFailure
from gateway_service.simulations.faults import FaultService

log = get_logger(__name__)

TERMINAL_STATUSES = frozenset({"COMPLETED", "FAILED", "CANCELLED", "REVERSED"})
FORWARD_TRANSFER_PATH = ("CREATED", "VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "COMPLETED")
CURRENCY = "USD"


class ScenarioError(Exception):
    """Aborts a scenario with a bilingual explanation. / Senaryoyu iki dilli açıklamayla durdurur."""

    def __init__(self, message: str, message_tr: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.message_tr = message_tr
        self.data = data or {}


@dataclass(frozen=True)
class Timing:
    """Scenario timing; ``scale`` shrinks scenario-specific waits (tests use small values).

    Senaryo zamanlaması; ``scale`` senaryoya özgü beklemeleri küçültür (testler küçük değerler kullanır).
    """

    scale: float = 1.0
    poll_interval: float = 0.5
    payment_timeout: float = 120.0
    health_timeout: float = 120.0
    fault_ttl: int = 300
    # Services cache chaos flags for ~1 s; wait this long after setting/clearing a fault.
    # Servisler hata bayraklarını ~1 sn önbellekler; bayrak değişince bu kadar beklenir.
    fault_propagation: float = 1.5

    def seconds(self, value: float) -> float:
        return value * self.scale

    def millis(self, value: int) -> int:
        return max(1, round(value * self.scale))

    @property
    def balance_timeout(self) -> float:
        return min(self.payment_timeout, 30.0)


@dataclass
class Customer:
    label: str
    user_id: str
    email: str
    token: str = field(repr=False)


def money(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("NaN")


def plain(value: Any) -> Any:
    """Make values JSON friendly (Decimal → string). / Değerleri JSON uyumlu yap."""
    if isinstance(value, Decimal):
        return f"{value:.2f}" if value.is_finite() else str(value)
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [plain(v) for v in value]
    return value


def generate_password() -> str:
    """Strong random password matching the identity policy (≥10 chars, upper, lower, digit, symbol)."""
    return f"Sim{secrets.token_hex(8)}A7!"


def new_key(tag: str) -> str:
    """Idempotency key (8–128 chars of ``[A-Za-z0-9_-:.]``)."""
    return f"sim-{tag}-{uuid.uuid4().hex[:24]}"


def history_complete(payment: dict[str, Any], expected: Iterable[str]) -> tuple[bool, list[str]]:
    """``status_history`` starts at CREATED, is a consistent chain and visits ``expected`` in order.

    Durum geçmişi CREATED ile başlar, kesintisiz bir zincirdir ve beklenen durumları sırayla içerir.
    """
    history = payment.get("status_history") or []
    seq = [h.get("to_status") for h in history]
    if not history or seq[0] != "CREATED" or history[0].get("from_status") not in (None, ""):
        return False, seq
    chain = all(history[i].get("from_status") == history[i - 1].get("to_status") for i in range(1, len(history)))
    remaining = iter(seq)
    in_order = all(status in remaining for status in expected)
    return chain and in_order, seq


class ScenarioContext:
    def __init__(
        self,
        *,
        run: dict[str, Any],
        client: SimulationClient,
        admin_token: str,
        timing: Timing,
        email_domain: str,
        persist: Callable[[], Awaitable[None]],
        fallback_faults: FaultService,
    ) -> None:
        self.run = run
        self.client = client
        self.admin_token = admin_token
        self.timing = timing
        self.email_domain = email_domain
        self._persist = persist
        self.fallback_faults = fallback_faults
        self.checks: list[dict[str, Any]] = []
        self.summary: dict[str, Any] = {}
        self.injected: list[tuple[str, str]] = []
        self.pinned: list[tuple[str, str]] = []  # cleared only at the end of the run / yalnızca sonda temizlenir

    # ------------------------------------------------------------------ log & checks
    async def step(self, message: str, message_tr: str, level: str = "INFO", /, **data: Any) -> None:
        """Append a timestamped bilingual step (``level`` is stored as ``status``) and persist the run."""
        self.run.setdefault("steps", []).append(
            {
                "at": datetime.now(UTC).isoformat(),
                "message": message,
                "message_tr": message_tr,
                "status": level,
                "data": plain(data),
            }
        )
        await self._persist()

    async def check(
        self, name: str, passed: bool, *, expected: Any, actual: Any, description: str, description_tr: str
    ) -> bool:
        entry = {
            "name": name,
            "description": description,
            "description_tr": description_tr,
            "expected": plain(expected),
            "actual": plain(actual),
            "passed": bool(passed),
        }
        self.checks.append(entry)
        if passed:
            await self.step(
                f"Check passed: {description}",
                f"Kontrol başarılı: {description_tr}",
                "SUCCESS",
                check=name,
                actual=actual,
            )
        else:
            await self.step(
                f"Check FAILED: {description}",
                f"Kontrol BAŞARISIZ: {description_tr}",
                "ERROR",
                check=name,
                expected=expected,
                actual=actual,
            )
        return bool(passed)

    def verification(self) -> dict[str, Any]:
        passed = bool(self.checks) and all(c["passed"] for c in self.checks)
        return {
            "passed": passed,
            "checks_total": len(self.checks),
            "checks_passed": sum(1 for c in self.checks if c["passed"]),
            "checks": list(self.checks),
            "summary": plain(self.summary),
        }

    # ------------------------------------------------------------------ HTTP
    async def call(
        self, method: str, path: str, *, token: str | None, expect: set[int], what: str, what_tr: str, **kwargs: Any
    ) -> ApiResult:
        try:
            result = await self.client.request(method, path, token=token, **kwargs)
        except (ClientTimeout, TransportFailure) as exc:
            raise ScenarioError(f"{what} failed: {exc}", f"{what_tr} başarısız: {exc}") from exc
        if result.status not in expect:
            raise ScenarioError(
                f"{what} failed: {result.describe()}",
                f"{what_tr} başarısız: {result.describe()}",
                {"status": result.status, "body": result.body},
            )
        return result

    # ------------------------------------------------------------------ faults
    async def settle(self) -> None:
        if self.timing.fault_propagation > 0:
            await asyncio.sleep(self.timing.fault_propagation)

    async def inject(
        self, service: str, fault: str, value: Any = "1", *, ttl: int | None = None, settle: bool = True
    ) -> None:
        self.injected.append((service, fault))  # tracked first so ``clear_faults`` always undoes it
        ttl_seconds = int(ttl or self.timing.fault_ttl)
        await self.call(
            "POST",
            "/api/v1/admin/simulations/faults",
            token=self.admin_token,
            expect={200, 201},
            what=f"Injecting fault {service}.{fault}",
            what_tr=f"{service}.{fault} hatası ekleme",
            json={"service": service, "fault": fault, "value": str(value), "ttl_seconds": ttl_seconds},
        )
        await self.step(
            f"Fault injected: {service}.{fault}={value} (expires in {ttl_seconds} s)",
            f"Hata eklendi: {service}.{fault}={value} ({ttl_seconds} sn sonra kendiliğinden silinir)",
            "WARNING",
            service=service,
            fault=fault,
            value=str(value),
            ttl_seconds=ttl_seconds,
        )
        if settle:
            await self.settle()

    async def inject_many(self, faults: Iterable[tuple[str, str, Any]], *, ttl: int | None = None) -> None:
        for service, fault, value in faults:
            await self.inject(service, fault, value, ttl=ttl, settle=False)
        await self.settle()

    async def pin_fraud_approve(self) -> None:
        """Pin fraud decisions to APPROVE for the whole run (deterministic demos).

        Freshly registered customers sending bursts of payments would otherwise trip velocity /
        new-beneficiary rules and park the saga in manual review. / Sentetik müşteriler hız kurallarına
        takılıp manuel incelemeye düşmesin diye dolandırıcılık kararı çalıştırma boyunca APPROVE'a sabitlenir.
        """
        ttl = int(self.timing.payment_timeout * 4) + 300
        await self.inject("fraud", "force_fraud_decision", "APPROVE", ttl=ttl, settle=False)
        self.injected.remove(("fraud", "force_fraud_decision"))
        self.pinned.append(("fraud", "force_fraud_decision"))
        await self.step(
            "Fraud decisions pinned to APPROVE for this run so synthetic customers are not sent to manual review",
            "Sentetik müşteriler manuel incelemeye düşmesin diye bu çalıştırmada dolandırıcılık kararı APPROVE",
        )

    async def clear_faults(self, *, include_pinned: bool = False) -> None:
        """Clear every fault this scenario injected (API first, direct Redis as fallback).

        Senaryonun eklediği tüm hataları temizle (önce API, gerekirse doğrudan Redis).
        """
        if include_pinned:
            self.injected.extend(self.pinned)
            self.pinned.clear()
        if not self.injected:
            return
        pending = list(dict.fromkeys(self.injected))
        self.injected.clear()
        failed: list[str] = []
        for service, fault in pending:
            cleared = False
            try:
                result = await self.client.request(
                    "DELETE",
                    "/api/v1/admin/simulations/faults",
                    token=self.admin_token,
                    params={"service": service, "fault": fault},
                )
                cleared = result.ok
            except (ClientTimeout, TransportFailure):
                cleared = False
            if not cleared:
                try:
                    await self.fallback_faults.clear(service, fault)
                    cleared = True
                except Exception as exc:  # noqa: BLE001
                    log.error("simulation_fault_clear_failed", service=service, fault=fault, error=str(exc))
            if not cleared:
                failed.append(f"{service}.{fault}")
        names = ", ".join(f"{s}.{f}" for s, f in pending)
        if failed:
            await self.step(
                f"Could not clear faults {failed}; they expire with their TTL",
                f"{failed} hataları temizlenemedi; süreleri dolunca kendiliğinden silinecek",
                "ERROR",
            )
        else:
            await self.step(f"Faults cleared: {names}", f"Hatalar temizlendi: {names}", "SUCCESS")
        await self.settle()

    # ------------------------------------------------------------------ customers & accounts
    async def register_customer(self, label: str) -> Customer:
        email = f"sim-{uuid.uuid4()}@{self.email_domain}"
        result = await self.call(
            "POST",
            "/api/v1/auth/register",
            token=None,
            expect={200, 201},
            what=f"Registering synthetic customer {label}",
            what_tr=f"Sentetik müşteri {label} kaydı",
            json={
                "email": email,
                "password": generate_password(),
                "first_name": "Sim",
                "last_name": label,
                "preferred_language": "en",
            },
        )
        body = result.body if isinstance(result.body, dict) else {}
        user_id = (body.get("user") or {}).get("id")
        token = (body.get("tokens") or {}).get("access")
        if not user_id or not token:
            raise ScenarioError(
                "Registration response did not contain a user id and an access token",
                "Kayıt yanıtında kullanıcı kimliği ve erişim tokenı yok",
            )
        await self.step(
            f"Registered synthetic customer {label} ({email})",
            f"Sentetik müşteri {label} kaydedildi ({email})",
            "SUCCESS",
            user_id=user_id,
            email=email,
        )
        return Customer(label, str(user_id), email, token)

    async def open_account(self, customer: Customer, nickname: str) -> str:
        result = await self.call(
            "POST",
            "/api/v1/accounts",
            token=customer.token,
            expect={200, 201},
            what=f"Opening account for {customer.label}",
            what_tr=f"{customer.label} için hesap açma",
            json={"account_type": "CHECKING", "currency": CURRENCY, "nickname": nickname},
        )
        account_id = result.body.get("id") if isinstance(result.body, dict) else None
        if not account_id:
            raise ScenarioError("Account creation response has no id", "Hesap oluşturma yanıtında kimlik yok")
        await self.step(
            f"{customer.label} opened {CURRENCY} account '{nickname}'",
            f"{customer.label}, '{nickname}' adlı {CURRENCY} hesabını açtı",
            "SUCCESS",
            account_id=account_id,
        )
        return str(account_id)

    async def balance(self, customer: Customer, account_id: str) -> tuple[Decimal, Decimal]:
        result = await self.call(
            "GET",
            f"/api/v1/accounts/{account_id}/balance",
            token=customer.token,
            expect={200},
            what="Reading account balance",
            what_tr="Hesap bakiyesi okuma",
        )
        body = result.body if isinstance(result.body, dict) else {}
        return money(body.get("available_balance")), money(body.get("reserved_balance", "0"))

    # ------------------------------------------------------------------ payments
    @staticmethod
    def transfer_body(source: str, destination: str, amount: str) -> dict[str, Any]:
        return {
            "source_account_id": source,
            "destination_account_id": destination,
            "amount": amount,
            "currency": CURRENCY,
            "description": "FinFlow failure simulation transfer",
        }

    @staticmethod
    def withdrawal_body(account_id: str, amount: str) -> dict[str, Any]:
        return {
            "account_id": account_id,
            "amount": amount,
            "currency": CURRENCY,
            "description": "FinFlow failure simulation withdrawal",
        }

    async def create_payment(
        self, kind: str, customer: Customer, body: dict[str, Any], key: str, *, timeout: float | None = None
    ) -> ApiResult:
        """Raw POST (may raise ``ClientTimeout`` / ``TransportFailure``). / Ham POST isteği."""
        return await self.client.request(
            "POST", f"/api/v1/payments/{kind}", token=customer.token, json=body, idempotency_key=key, timeout=timeout
        )

    async def create_payment_checked(self, kind: str, customer: Customer, body: dict[str, Any], key: str) -> str:
        try:
            result = await self.create_payment(kind, customer, body, key)
        except (ClientTimeout, TransportFailure) as exc:
            raise ScenarioError(
                f"POST /payments/{kind} failed: {exc}", f"POST /payments/{kind} başarısız: {exc}"
            ) from exc
        payment_id = result.body.get("id") if isinstance(result.body, dict) else None
        if not result.ok or not payment_id:
            raise ScenarioError(
                f"POST /payments/{kind} rejected: {result.describe()}",
                f"POST /payments/{kind} reddedildi: {result.describe()}",
                {"body": result.body},
            )
        await self.step(
            f"Payment {payment_id} accepted ({result.describe()}, {kind})",
            f"{payment_id} ödemesi kabul edildi ({result.describe()}, {kind})",
            "SUCCESS",
            payment_id=payment_id,
            idempotency_key=key,
        )
        return str(payment_id)

    async def retry_same_key(self, kind: str, customer: Customer, body: dict[str, Any], key: str) -> ApiResult:
        """Retry a POST with the original Idempotency-Key until the platform answers.

        Aynı Idempotency-Key ile isteği platform yanıt verene kadar yeniden dene.
        """
        deadline = time.monotonic() + self.timing.balance_timeout
        while True:
            reason: str
            result: ApiResult | None = None
            try:
                result = await self.create_payment(kind, customer, body, key)
                reason = result.describe()
            except (ClientTimeout, TransportFailure) as exc:
                reason = str(exc)
            if result is not None and result.ok and isinstance(result.body, dict) and result.body.get("id"):
                return result
            transient = (
                result is None
                or result.status in (502, 503, 504)
                or (result.status == 409 and result.error_code != "IDEMPOTENCY_KEY_REUSED")
            )
            if not transient or time.monotonic() >= deadline:
                raise ScenarioError(
                    f"Retry with the same Idempotency-Key failed: {reason}",
                    f"Aynı Idempotency-Key ile yeniden deneme başarısız: {reason}",
                )
            await self.step(
                f"Retry not accepted yet ({reason}); trying again",
                f"Yeniden deneme henüz kabul edilmedi ({reason}); tekrar deneniyor",
            )
            await asyncio.sleep(self.timing.poll_interval)

    async def get_payment(self, customer: Customer, payment_id: str) -> dict[str, Any] | None:
        """Payment or ``None`` on a transient error (gateway/upstream hiccup). / Geçici hatada ``None``."""
        try:
            result = await self.client.request("GET", f"/api/v1/payments/{payment_id}", token=customer.token)
        except (ClientTimeout, TransportFailure):
            return None
        if result.ok and isinstance(result.body, dict):
            return result.body
        if result.status in (404, 429, 502, 503, 504):
            return None
        raise ScenarioError(
            f"Reading payment {payment_id} failed: {result.describe()}",
            f"{payment_id} ödemesi okunamadı: {result.describe()}",
        )

    async def wait_all_terminal(
        self,
        customer: Customer,
        payment_ids: list[str],
        *,
        timeout: float | None = None,
        on_poll: Callable[[], Awaitable[None]] | None = None,
        log_transitions: bool = True,
        account_id: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Poll until every payment is terminal. With ``account_id`` one list call per round replaces N
        single reads, keeping the request rate under the gateway's per-principal limit.

        Tüm ödemeler son duruma ulaşana kadar bekle; ``account_id`` verilirse tur başına tek liste çağrısı yapılır.
        """
        limit = timeout or self.timing.payment_timeout
        deadline = time.monotonic() + limit
        pending = list(dict.fromkeys(payment_ids))
        done: dict[str, dict[str, Any]] = {}
        last: dict[str, str | None] = {}
        while True:
            snapshot: dict[str, dict[str, Any]] = {}
            if account_id is not None:
                snapshot = {str(p.get("id")): p for p in await self.list_payments(customer, account_id)}
            for pid in list(pending):
                payment = snapshot.get(pid) if account_id is not None else await self.get_payment(customer, pid)
                if payment is None:
                    continue
                status = payment.get("status")
                if log_transitions and status != last.get(pid):
                    await self.step(
                        f"Payment {pid} status: {status}",
                        f"{pid} ödemesinin durumu: {status}",
                        payment_id=pid,
                        status=status,
                    )
                last[pid] = status
                if status in TERMINAL_STATUSES:
                    done[pid] = payment
                    pending.remove(pid)
            if on_poll is not None:
                await on_poll()
            if not pending:
                return done
            if time.monotonic() >= deadline:
                states = {pid: last.get(pid) for pid in pending}
                raise ScenarioError(
                    f"Timed out after {limit:g} s waiting for payments to reach a terminal status (last: {states})",
                    f"Ödemelerin son duruma ulaşması {limit:g} sn içinde gerçekleşmedi (son durumlar: {states})",
                    {"pending": states},
                )
            await asyncio.sleep(self.timing.poll_interval)

    async def wait_terminal(self, customer: Customer, payment_id: str, **kwargs: Any) -> dict[str, Any]:
        return (await self.wait_all_terminal(customer, [payment_id], **kwargs))[payment_id]

    async def list_payments(
        self, customer: Customer, account_id: str, payment_type: str | None = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"account_id": account_id, "page_size": 100}
        if payment_type:
            params["payment_type"] = payment_type
        result = await self.call(
            "GET",
            "/api/v1/payments",
            token=customer.token,
            expect={200},
            params=params,
            what="Listing payments",
            what_tr="Ödemeleri listeleme",
        )
        items = result.body.get("items", []) if isinstance(result.body, dict) else []
        return [
            p
            for p in items
            if account_id in (p.get("source_account_id"), p.get("destination_account_id"))
            and (payment_type is None or p.get("payment_type") == payment_type)
        ]

    async def fund(self, customer: Customer, account_id: str, amount: str) -> dict[str, Any]:
        """Simulated cash deposit; retries while the new account propagates to the payment service.

        Simüle nakit yatırma; yeni hesap ödeme servisine yayılana kadar (nihai tutarlılık) yeniden dener.
        """
        deadline = time.monotonic() + self.timing.payment_timeout
        started = time.monotonic()
        announced = False
        while True:
            try:
                result = await self.create_payment(
                    "deposits",
                    customer,
                    {
                        "account_id": account_id,
                        "amount": amount,
                        "currency": CURRENCY,
                        "description": "FinFlow failure simulation funding",
                    },
                    new_key("fund"),
                )
            except (ClientTimeout, TransportFailure) as exc:
                raise ScenarioError(f"Funding deposit failed: {exc}", f"Fonlama yatırımı başarısız: {exc}") from exc
            if result.ok and isinstance(result.body, dict) and result.body.get("id"):
                break
            if result.status in (404, 422) and time.monotonic() < deadline:
                if not announced:
                    announced = True
                    await self.step(
                        f"Account not yet known to the payment service ({result.describe()}); retrying",
                        f"Hesap henüz ödeme servisine yansımadı ({result.describe()}); yeniden deneniyor",
                    )
                await asyncio.sleep(self.timing.poll_interval)
                continue
            raise ScenarioError(
                f"Funding deposit rejected: {result.describe()}",
                f"Fonlama yatırımı reddedildi: {result.describe()}",
                {"body": result.body},
            )
        payment = await self.wait_terminal(customer, str(result.body["id"]), log_transitions=False)
        latency_ms = round((time.monotonic() - started) * 1000)
        if payment.get("status") != "COMPLETED":
            raise ScenarioError(
                f"Funding deposit ended {payment.get('status')} ({payment.get('failure_code')})",
                f"Fonlama yatırımı {payment.get('status')} durumunda bitti ({payment.get('failure_code')})",
            )
        self.summary.setdefault("funding_latency_ms", latency_ms)
        await self.step(
            f"Deposited {amount} {CURRENCY} into {customer.label}'s account ({latency_ms} ms)",
            f"{customer.label} hesabına {amount} {CURRENCY} yatırıldı ({latency_ms} ms)",
            "SUCCESS",
            payment_id=payment.get("id"),
            latency_ms=latency_ms,
        )
        return payment

    async def require_balance(self, customer: Customer, account_id: str, expected: str) -> None:
        available, reserved = await self.balance(customer, account_id)
        if available != money(expected) or reserved != 0:
            raise ScenarioError(
                f"Precondition failed: balance is {available} (reserved {reserved}), expected {expected}",
                f"Ön koşul sağlanmadı: bakiye {available} (bloke {reserved}), beklenen {expected}",
            )

    async def setup_pair(self, initial: str = "1000.00") -> tuple[Customer, Customer, str, str]:
        """Alice (account A funded with ``initial``) and Bob (empty account B). / Alice (A) ve Bob (B)."""
        await self.step(
            f"Preparing two synthetic customers; A starts with {initial} {CURRENCY}, B with 0",
            f"İki sentetik müşteri hazırlanıyor; A {initial} {CURRENCY}, B 0 bakiyeyle başlıyor",
        )
        # B is opened first: by the time A's funding saga completes, B is known to the payment service
        # (account.created projection). / B önce açılır; A fonlandığında B ödeme servisinde görünür olur.
        bob = await self.register_customer("Bob")
        account_b = await self.open_account(bob, "Simulation B")
        alice = await self.register_customer("Alice")
        account_a = await self.open_account(alice, "Simulation A")
        await self.fund(alice, account_a, initial)
        await self.require_balance(alice, account_a, initial)
        self.summary.update(account_a=account_a, account_b=account_b)
        return alice, bob, account_a, account_b

    # ------------------------------------------------------------------ staff calls (ADMIN token)
    async def trial_balance(self) -> dict[str, Any]:
        result = await self.call(
            "GET",
            "/api/v1/ledger/trial-balance",
            token=self.admin_token,
            expect={200},
            what="Reading the ledger trial balance",
            what_tr="Defter mizanını okuma",
        )
        return result.body if isinstance(result.body, dict) else {}

    async def ledger_entries(self, **filters: Any) -> list[dict[str, Any]]:
        result = await self.call(
            "GET",
            "/api/v1/ledger/entries",
            token=self.admin_token,
            expect={200},
            params={**filters, "page_size": 100},
            what="Listing ledger entries",
            what_tr="Defter kayıtlarını listeleme",
        )
        return list(result.body.get("items", [])) if isinstance(result.body, dict) else []

    async def system_health(self) -> dict[str, Any]:
        result = await self.call(
            "GET",
            "/api/v1/system/health",
            token=self.admin_token,
            expect={200},
            what="Reading system health",
            what_tr="Sistem sağlığını okuma",
        )
        return result.body if isinstance(result.body, dict) else {}

    async def system_outbox(self) -> dict[str, Any]:
        result = await self.call(
            "GET",
            "/api/v1/system/outbox",
            token=self.admin_token,
            expect={200},
            what="Reading outbox statistics",
            what_tr="Outbox istatistiklerini okuma",
        )
        return result.body if isinstance(result.body, dict) else {}

    async def saga(self, payment_id: str) -> list[dict[str, Any]]:
        try:
            result = await self.client.request("GET", f"/api/v1/sagas/{payment_id}", token=self.admin_token)
        except (ClientTimeout, TransportFailure):
            return []
        return list(result.body.get("items", [])) if result.ok and isinstance(result.body, dict) else []

    async def wait_service_ready(self, name: str) -> list[str]:
        """Poll ``/system/health`` until ``name`` is ``ok``; returns the statuses seen.

        ``/system/health`` üzerinden servis ``ok`` olana kadar bekle; görülen durumları döndürür.
        """
        deadline = time.monotonic() + self.timing.health_timeout
        seen: list[str] = []
        while True:
            health = await self.system_health()
            status = next((s.get("status") for s in health.get("services", []) if s.get("name") == name), "missing")
            if not seen or seen[-1] != status:
                seen.append(status)
                await self.step(
                    f"{name} service health: {status}",
                    f"{name} servis sağlığı: {status}",
                    "SUCCESS" if status == "ok" else "WARNING",
                    status=status,
                )
            if status == "ok":
                return seen
            if time.monotonic() >= deadline:
                raise ScenarioError(
                    f"Timed out after {self.timing.health_timeout:g} s waiting for {name} to become ready",
                    f"{name} servisinin hazır olması {self.timing.health_timeout:g} sn içinde gerçekleşmedi",
                )
            await asyncio.sleep(self.timing.poll_interval)

    # ------------------------------------------------------------------ reusable verifications
    async def expect_balance(
        self,
        name: str,
        customer: Customer,
        account_id: str,
        expected_available: str,
        *,
        expected_reserved: str = "0.00",
        description: str,
        description_tr: str,
    ) -> bool:
        """Poll until the balance converges (eventual consistency), then record a check."""
        want = (money(expected_available), money(expected_reserved))
        deadline = time.monotonic() + self.timing.balance_timeout
        while True:
            actual = await self.balance(customer, account_id)
            if actual == want or time.monotonic() >= deadline:
                break
            await asyncio.sleep(self.timing.poll_interval)
        return await self.check(
            name,
            actual == want,
            expected={"available": want[0], "reserved": want[1]},
            actual={"available": actual[0], "reserved": actual[1]},
            description=description,
            description_tr=description_tr,
        )

    async def expect_trial_balanced(self) -> bool:
        tb = await self.trial_balance()
        return await self.check(
            "trial_balance",
            tb.get("all_balanced") is True,
            expected={"all_balanced": True},
            actual={"all_balanced": tb.get("all_balanced"), "currencies": tb.get("currencies")},
            description="Ledger trial balance: total debits equal total credits in every currency",
            description_tr="Defter mizanı: her para biriminde toplam borç toplam alacağa eşit",
        )

    async def expect_single_ledger_entry(self, payment_id: str) -> bool:
        entries = await self.ledger_entries(payment_id=payment_id)
        refs = [e.get("reference") for e in entries]
        return await self.check(
            "single_ledger_entry",
            refs == [f"PAY-{payment_id}"],
            expected=[f"PAY-{payment_id}"],
            actual=refs,
            description="Exactly one journal entry (PAY-<id>) was posted for the payment",
            description_tr="Ödeme için tam olarak bir yevmiye kaydı (PAY-<id>) oluşturuldu",
        )

    async def expect_status(self, payment: dict[str, Any], expected: str) -> bool:
        return await self.check(
            f"payment_{expected.lower()}",
            payment.get("status") == expected,
            expected=expected,
            actual={"status": payment.get("status"), "failure_code": payment.get("failure_code")},
            description=f"Payment finished with status {expected}",
            description_tr=f"Ödeme {expected} durumuyla sonuçlandı",
        )
