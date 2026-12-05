"""Failure simulation scenarios (docs/api.md §9). / Hata simülasyonu senaryoları.

Each scenario prepares synthetic customers, injects faults, drives the platform through the public API,
clears its faults in a ``finally`` block and records verification checks proving that no money was lost
or duplicated. Her senaryo sentetik müşteriler hazırlar, hata ekler, platformu herkese açık API ile
çalıştırır, hataları ``finally`` bloğunda temizler ve para kaybı/çift işlem olmadığını kanıtlayan
kontroller kaydeder.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from gateway_service.simulations.client import ApiResult, ClientTimeout, TransportFailure
from gateway_service.simulations.context import (
    FORWARD_TRANSFER_PATH,
    ScenarioContext,
    ScenarioError,
    history_complete,
    money,
    new_key,
)

AMOUNT = "200.00"
INITIAL = "1000.00"
ScenarioFn = Callable[[ScenarioContext], Awaitable[None]]


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    name_tr: str
    description: str
    description_tr: str
    faults: tuple[str, ...]
    run: ScenarioFn
    # Every run pins fraud.force_fraud_decision=APPROVE first (see ScenarioContext.pin_fraud_approve).
    pin_fraud_approve: bool = True

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "name_tr": self.name_tr,
            "description": self.description,
            "description_tr": self.description_tr,
            "faults": list(self.faults),
        }


# ---------------------------------------------------------------------------------------- shared checks
async def _transfer_outcome(
    ctx: ScenarioContext, alice: Any, bob: Any, a: str, b: str, payment: dict[str, Any], *, ledger: bool = True
) -> None:
    """Standard verification of a successful 200.00 transfer A → B. / Başarılı transferin standart doğrulaması."""
    await ctx.expect_status(payment, "COMPLETED")
    await ctx.expect_balance(
        "balance_a",
        alice,
        a,
        "800.00",
        description="Account A was debited exactly once (1000.00 → 800.00)",
        description_tr="A hesabından tam olarak bir kez düşüldü (1000.00 → 800.00)",
    )
    await ctx.expect_balance(
        "balance_b",
        bob,
        b,
        "200.00",
        description="Account B was credited exactly once (+200.00)",
        description_tr="B hesabına tam olarak bir kez eklendi (+200.00)",
    )
    if ledger:
        await ctx.expect_single_ledger_entry(str(payment.get("id")))
    await ctx.expect_trial_balanced()


async def _unchanged_balances(ctx: ScenarioContext, alice: Any, bob: Any, a: str, b: str) -> None:
    await ctx.expect_balance(
        "balance_a_unchanged",
        alice,
        a,
        INITIAL,
        description="Account A is unchanged (1000.00, nothing reserved)",
        description_tr="A hesabı değişmedi (1000.00, bloke tutar yok)",
    )
    await ctx.expect_balance(
        "balance_b_unchanged",
        bob,
        b,
        "0.00",
        description="Account B is unchanged (0.00)",
        description_tr="B hesabı değişmedi (0.00)",
    )


async def _single_transfer_for(ctx: ScenarioContext, alice: Any, a: str, payment_id: str | None) -> None:
    transfers = await ctx.list_payments(alice, a, "TRANSFER")
    ids = [t.get("id") for t in transfers]
    await ctx.check(
        "single_payment",
        ids == [payment_id],
        expected={"count": 1, "id": payment_id},
        actual={"count": len(ids), "ids": ids},
        description="Exactly one transfer exists for the request (no duplicate payment)",
        description_tr="İstek için tam olarak bir transfer var (çift ödeme yok)",
    )


async def _attempt_with_timeout(ctx: ScenarioContext, alice: Any, body: dict[str, Any], key: str) -> bool:
    """POST with a short client timeout; returns True if the client timed out."""
    client_timeout = ctx.timing.seconds(1.0)
    await ctx.step(
        f"Client sends POST /payments/transfers ({AMOUNT}) with Idempotency-Key {key} and a "
        f"{client_timeout:g} s timeout",
        f"İstemci {key} Idempotency-Key ve {client_timeout:g} sn zaman aşımıyla POST /payments/transfers "
        f"({AMOUNT}) gönderiyor",
        idempotency_key=key,
    )
    try:
        first = await ctx.create_payment("transfers", alice, body, key, timeout=client_timeout)
    except ClientTimeout:
        await ctx.step(
            "Client timed out – it cannot know whether the transfer was created",
            "İstemci zaman aşımına uğradı – transferin oluşturulup oluşturulmadığını bilemiyor",
            "WARNING",
        )
        return True
    await ctx.step(
        f"Unexpected: the request answered within the timeout ({first.describe()})",
        f"Beklenmedik: istek zaman aşımı dolmadan yanıtlandı ({first.describe()})",
        "WARNING",
    )
    return False


async def _timeout_check(ctx: ScenarioContext, timed_out: bool) -> None:
    await ctx.check(
        "client_timeout_observed",
        timed_out,
        expected=True,
        actual=timed_out,
        description="The first request timed out on the client (delay_ms fault effective)",
        description_tr="İlk istek istemcide zaman aşımına uğradı (delay_ms hatası etkili)",
    )


async def _replay_checks(ctx: ScenarioContext, retry: ApiResult) -> None:
    await ctx.check(
        "idempotent_replay",
        retry.replayed,
        expected="Idempotent-Replayed: true",
        actual=retry.headers.get("Idempotent-Replayed"),
        description="The retry returned the stored response (Idempotent-Replayed: true)",
        description_tr="Yeniden deneme saklanan yanıtı döndürdü (Idempotent-Replayed: true)",
    )


# ---------------------------------------------------------------------------------------- scenarios
async def duplicate_request_timeout(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    key, body = new_key("dup"), ctx.transfer_body(a, b, AMOUNT)
    try:
        await ctx.inject("payment", "delay_ms", ctx.timing.millis(3000))
        timed_out = await _attempt_with_timeout(ctx, alice, body, key)
    finally:
        await ctx.clear_faults()
    await ctx.step("Client retries with the SAME Idempotency-Key", "İstemci AYNI Idempotency-Key ile yeniden deniyor")
    retry = await ctx.retry_same_key("transfers", alice, body, key)
    payment_id = str(retry.body["id"])
    await ctx.step(
        f"Retry returned payment {payment_id} ({retry.describe()}, Idempotent-Replayed="
        f"{retry.headers.get('Idempotent-Replayed')})",
        f"Yeniden deneme {payment_id} ödemesini döndürdü ({retry.describe()}, Idempotent-Replayed="
        f"{retry.headers.get('Idempotent-Replayed')})",
        payment_id=payment_id,
    )
    final = await ctx.wait_terminal(alice, payment_id)
    await _timeout_check(ctx, timed_out)
    await _replay_checks(ctx, retry)
    await _single_transfer_for(ctx, alice, a, payment_id)
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    complete, seq = history_complete(final, FORWARD_TRANSFER_PATH)
    await ctx.check(
        "status_history_complete",
        complete,
        expected=list(FORWARD_TRANSFER_PATH),
        actual=seq,
        description="status_history is a complete chain CREATED → … → COMPLETED",
        description_tr="status_history eksiksiz bir zincir: CREATED → … → COMPLETED",
    )
    ctx.summary.update(payment_id=payment_id, idempotency_key=key)


async def payment_service_crash(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    key, body = new_key("crash"), ctx.transfer_body(a, b, AMOUNT)
    crashed = False
    try:
        await ctx.inject("payment", "crash_after_commit", "1", ttl=60)
        await ctx.step(
            "Client sends the transfer; the payment service commits it and crashes before responding",
            "İstemci transferi gönderiyor; ödeme servisi işlemi kaydedip yanıt vermeden çöküyor",
        )
        try:
            first = await ctx.create_payment("transfers", alice, body, key)
            crashed = first.status in (502, 503, 504)
            await ctx.step(
                f"Client received {first.describe()}", f"İstemci {first.describe()} yanıtını aldı", "WARNING"
            )
        except (TransportFailure, ClientTimeout) as exc:
            crashed = True
            await ctx.step(f"Connection error: {exc}", f"Bağlantı hatası: {exc}", "WARNING")
    finally:
        # Cleared immediately so the restarted process does not crash again.
        # Yeniden başlayan süreç tekrar çökmesin diye hemen temizlenir.
        await ctx.clear_faults()
    seen = await ctx.wait_service_ready("payment")
    await ctx.step("Client retries with the SAME Idempotency-Key", "İstemci AYNI Idempotency-Key ile yeniden deniyor")
    retry = await ctx.retry_same_key("transfers", alice, body, key)
    payment_id = str(retry.body["id"])
    final = await ctx.wait_terminal(alice, payment_id)
    await ctx.check(
        "crash_observed",
        crashed,
        expected=True,
        actual=crashed,
        description="The first request failed with a connection error (crash after commit)",
        description_tr="İlk istek bağlantı hatasıyla sonuçlandı (kayıttan sonra çökme)",
    )
    await _replay_checks(ctx, retry)
    await _single_transfer_for(ctx, alice, a, payment_id)
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(payment_id=payment_id, health_states_seen=seen)


async def ledger_outage(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    outage = ctx.timing.seconds(20)
    seen: list[str] = []
    try:
        await ctx.inject("ledger", "unavailable", "1", ttl=int(outage) + 120)
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("ledger")
        )
        await ctx.step(
            f"Ledger stays unavailable for {outage:g} s; watching the payment",
            f"Defter servisi {outage:g} sn erişilemez; ödeme izleniyor",
        )
        deadline = time.monotonic() + outage
        while time.monotonic() < deadline:
            payment = await ctx.get_payment(alice, payment_id)
            status = payment.get("status") if payment else None
            if status and (not seen or seen[-1] != status):
                seen.append(status)
                await ctx.step(
                    f"During the outage the payment is {status}", f"Kesinti sırasında ödeme {status}", status=status
                )
            await asyncio.sleep(ctx.timing.poll_interval)
    finally:
        await ctx.clear_faults()
    await ctx.step(
        "Ledger restored; the saga retries the posting", "Defter servisi geri geldi; saga kaydı yeniden deniyor"
    )
    final = await ctx.wait_terminal(alice, payment_id)
    await ctx.check(
        "not_terminal_during_outage",
        not ({"COMPLETED", "FAILED"} & set(seen)),
        expected="no COMPLETED/FAILED during outage",
        actual=seen,
        description="The payment neither completed nor failed while the ledger was down",
        description_tr="Defter kapalıyken ödeme ne tamamlandı ne de başarısız oldu",
    )
    await ctx.check(
        "processing_during_outage",
        bool(seen) and seen[-1] == "PROCESSING",
        expected="PROCESSING",
        actual=seen[-1] if seen else None,
        description="The payment waited in PROCESSING (ledger timeout never means failure)",
        description_tr="Ödeme PROCESSING durumunda bekledi (defter zaman aşımı başarısızlık değildir)",
    )
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(payment_id=payment_id, statuses_during_outage=seen, outage_seconds=outage)


KAFKA_SERVICES = ("payment", "orchestrator", "account", "ledger")


async def kafka_interruption(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    observe = ctx.timing.seconds(5)
    max_pending, status_during = 0, None
    try:
        await ctx.inject_many([(svc, "fail_publish", "1") for svc in KAFKA_SERVICES])
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("kafka")
        )
        deadline = time.monotonic() + observe
        while True:
            outbox = await ctx.system_outbox()
            pending = {
                i.get("service"): i.get("pending")
                for i in outbox.get("items", [])
                if i.get("service") in KAFKA_SERVICES
            }
            total = sum(v for v in pending.values() if isinstance(v, int))
            if total > max_pending:
                max_pending = total
                await ctx.step(
                    f"Outbox backlog growing while Kafka is unreachable: {pending}",
                    f"Kafka erişilemezken outbox birikimi artıyor: {pending}",
                    "WARNING",
                    pending=pending,
                )
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(ctx.timing.poll_interval)
        payment = await ctx.get_payment(alice, payment_id)
        status_during = payment.get("status") if payment else None
        await ctx.step(
            f"Payment status during the interruption: {status_during}",
            f"Kesinti sırasında ödeme durumu: {status_during}",
            status=status_during,
        )
    finally:
        await ctx.clear_faults()
    final = await ctx.wait_terminal(alice, payment_id)
    after = await ctx.system_outbox()
    await ctx.step(
        f"Outbox after recovery: total pending {after.get('total_pending')}",
        f"Kurtarma sonrası outbox: toplam bekleyen {after.get('total_pending')}",
        total_pending=after.get("total_pending"),
    )
    await ctx.check(
        "outbox_backlog_grew",
        max_pending > 0,
        expected="> 0",
        actual=max_pending,
        description="Events were kept in the transactional outbox while Kafka was unreachable",
        description_tr="Kafka erişilemezken olaylar transactional outbox'ta tutuldu",
    )
    await ctx.check(
        "not_completed_during_interruption",
        status_during not in ("COMPLETED", "FAILED"),
        expected="non-terminal",
        actual=status_during,
        description="The payment did not finish while events could not be published",
        description_tr="Olaylar yayımlanamazken ödeme sonuçlanmadı",
    )
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(payment_id=payment_id, max_outbox_pending=max_pending)


async def duplicate_events(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    try:
        await ctx.inject_many([(svc, "duplicate_publish", "1") for svc in ("orchestrator", "account", "ledger")])
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("dupevt")
        )
        await ctx.step(
            "Every event of this saga is published twice; consumers must discard duplicates",
            "Bu sagadaki her olay iki kez yayımlanıyor; tüketiciler kopyaları atmalı",
        )
        final = await ctx.wait_terminal(alice, payment_id)
    finally:
        await ctx.clear_faults()
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(payment_id=payment_id)


async def delayed_delivery(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    delay = ctx.timing.millis(4000)
    try:
        await ctx.inject("account", "outbox_delay_ms", delay)
        started = time.monotonic()
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("delay")
        )
        final = await ctx.wait_terminal(alice, payment_id)
        latency_ms = round((time.monotonic() - started) * 1000)
    finally:
        await ctx.clear_faults()
    baseline = ctx.summary.get("funding_latency_ms")
    await ctx.step(
        f"Transfer completed after {latency_ms} ms (baseline deposit {baseline} ms, account events "
        f"delayed by {delay} ms)",
        f"Transfer {latency_ms} ms sonra tamamlandı (referans yatırma {baseline} ms, hesap olayları "
        f"{delay} ms gecikmeli)",
        latency_ms=latency_ms,
        baseline_latency_ms=baseline,
    )
    await ctx.check(
        "latency_reflects_delay",
        latency_ms >= delay,
        expected=f">= {delay} ms",
        actual=f"{latency_ms} ms",
        description="Delayed event delivery slowed the saga down but did not break it",
        description_tr="Geciken olay teslimi sagayı yavaşlattı ama bozmadı",
    )
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(
        payment_id=payment_id, latency_ms=latency_ms, baseline_latency_ms=baseline, outbox_delay_ms=delay
    )


async def fraud_rejection(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    try:
        await ctx.inject("fraud", "force_fraud_decision", "REJECT")
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("fraud")
        )
        final = await ctx.wait_terminal(alice, payment_id)
    finally:
        await ctx.clear_faults()
    await ctx.expect_status(final, "FAILED")
    await _unchanged_balances(ctx, alice, bob, a, b)
    entries = await ctx.ledger_entries(payment_id=payment_id)
    await ctx.check(
        "no_ledger_entry",
        not entries,
        expected=[],
        actual=[e.get("reference") for e in entries],
        description="Nothing was posted to the ledger for the rejected payment",
        description_tr="Reddedilen ödeme için deftere hiçbir kayıt yazılmadı",
    )
    await ctx.expect_trial_balanced()
    ctx.summary.update(payment_id=payment_id, failure_code=final.get("failure_code"))


async def concurrent_withdrawals(ctx: ScenarioContext) -> None:
    alice = await ctx.register_customer("Alice")
    a = await ctx.open_account(alice, "Simulation A")
    await ctx.fund(alice, a, INITIAL)
    await ctx.require_balance(alice, a, INITIAL)
    await ctx.step(
        f"Sending 10 concurrent withdrawals of {AMOUNT} (2000.00 requested, {INITIAL} available)",
        f"Eşzamanlı 10 adet {AMOUNT} çekim gönderiliyor (2000.00 isteniyor, {INITIAL} mevcut)",
    )
    keys = [new_key(f"wd{i}") for i in range(10)]
    results = await asyncio.gather(
        *(ctx.create_payment("withdrawals", alice, ctx.withdrawal_body(a, AMOUNT), k) for k in keys),
        return_exceptions=True,
    )
    accepted: list[str] = []
    rejected_insufficient = 0
    for res in results:
        if isinstance(res, ApiResult) and res.ok and isinstance(res.body, dict) and res.body.get("id"):
            accepted.append(str(res.body["id"]))
        elif isinstance(res, ApiResult) and res.error_code == "INSUFFICIENT_FUNDS":
            rejected_insufficient += 1
        else:
            detail = res.describe() if isinstance(res, ApiResult) else repr(res)
            raise ScenarioError(
                f"Withdrawal request failed unexpectedly: {detail}",
                f"Çekim isteği beklenmedik şekilde başarısız: {detail}",
            )
    await ctx.step(
        f"{len(accepted)} withdrawals accepted, {rejected_insufficient} rejected synchronously",
        f"{len(accepted)} çekim kabul edildi, {rejected_insufficient} tanesi anında reddedildi",
    )
    lowest = {"available": money(INITIAL), "reserved": Decimal("0")}

    async def sample() -> None:
        available, reserved = await ctx.balance(alice, a)
        lowest["available"] = min(lowest["available"], available)
        lowest["reserved"] = min(lowest["reserved"], reserved)

    finals = await ctx.wait_all_terminal(alice, accepted, on_poll=sample, log_transitions=False, account_id=a)
    completed = [p for p in finals.values() if p.get("status") == "COMPLETED"]
    insufficient = rejected_insufficient + sum(
        1 for p in finals.values() if p.get("status") == "FAILED" and p.get("failure_code") == "INSUFFICIENT_FUNDS"
    )
    await ctx.step(
        f"Outcome: {len(completed)} COMPLETED, {insufficient} FAILED (INSUFFICIENT_FUNDS)",
        f"Sonuç: {len(completed)} COMPLETED, {insufficient} FAILED (INSUFFICIENT_FUNDS)",
    )
    await ctx.check(
        "five_completed",
        len(completed) == 5,
        expected=5,
        actual=len(completed),
        description="Exactly 5 withdrawals completed",
        description_tr="Tam olarak 5 çekim tamamlandı",
    )
    await ctx.check(
        "five_insufficient_funds",
        insufficient == 5,
        expected=5,
        actual=insufficient,
        description="Exactly 5 withdrawals failed with INSUFFICIENT_FUNDS",
        description_tr="Tam olarak 5 çekim INSUFFICIENT_FUNDS ile başarısız oldu",
    )
    await ctx.expect_balance(
        "final_balance_zero",
        alice,
        a,
        "0.00",
        description="Final balance is 0.00 with nothing reserved",
        description_tr="Son bakiye 0.00 ve bloke tutar yok",
    )
    await ctx.check(
        "never_negative",
        lowest["available"] >= 0 and lowest["reserved"] >= 0,
        expected=">= 0",
        actual=lowest,
        description="The balance never went negative while the withdrawals raced",
        description_tr="Çekimler yarışırken bakiye hiç negatife düşmedi",
    )
    entries = await ctx.ledger_entries(account_id=a)
    withdrawals = [e for e in entries if e.get("entry_type") == "WITHDRAWAL"]
    await ctx.check(
        "five_withdrawal_postings",
        len(withdrawals) == 5,
        expected=5,
        actual=len(withdrawals),
        description="The ledger holds exactly 5 withdrawal entries for the account",
        description_tr="Defterde hesap için tam olarak 5 çekim kaydı var",
    )
    await ctx.expect_trial_balanced()
    ctx.summary.update(
        account_a=a, completed=len(completed), insufficient_funds=insufficient, lowest_available=lowest["available"]
    )


async def saga_failure(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    try:
        await ctx.inject("account", "fail_capture", "1")
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("saga")
        )
        await ctx.step(
            "Capture will fail after the ledger posting; the saga must compensate",
            "Defter kaydından sonra tahsil (capture) başarısız olacak; saga telafi etmeli",
        )
        final = await ctx.wait_terminal(alice, payment_id)
    finally:
        await ctx.clear_faults()
    sagas = await ctx.saga(payment_id)
    if sagas:
        steps = [f"{s.get('step')}:{s.get('status')}" for s in sagas[0].get("steps", [])]
        await ctx.step(
            f"Saga {sagas[0].get('status')}: {', '.join(steps)}",
            f"Saga {sagas[0].get('status')}: {', '.join(steps)}",
            steps=steps,
        )
    await ctx.expect_status(final, "FAILED")
    await _unchanged_balances(ctx, alice, bob, a, b)
    refs = {e.get("reference") for e in await ctx.ledger_entries(payment_id=payment_id)}
    if f"REV-{payment_id}" not in refs:
        refs |= {e.get("reference") for e in await ctx.ledger_entries(reference=f"REV-{payment_id}")}
    expected_refs = {f"PAY-{payment_id}", f"REV-{payment_id}"}
    await ctx.check(
        "posting_and_reversal",
        expected_refs <= refs,
        expected=sorted(expected_refs),
        actual=sorted(r for r in refs if r),
        description="The ledger shows the original posting (PAY-) and its compensating reversal (REV-)",
        description_tr="Defterde asıl kayıt (PAY-) ve telafi edici ters kayıt (REV-) görünüyor",
    )
    await ctx.expect_trial_balanced()
    ctx.summary.update(payment_id=payment_id, failure_code=final.get("failure_code"))


async def notification_failure(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    try:
        await ctx.inject("notification", "fail_processing", "1")
        payment_id = await ctx.create_payment_checked(
            "transfers", alice, ctx.transfer_body(a, b, AMOUNT), new_key("notify")
        )
        final = await ctx.wait_terminal(alice, payment_id)
    finally:
        await ctx.clear_faults()
    await ctx.step(
        "Notifications are a side effect: their failure must not affect the payment",
        "Bildirimler yan etkidir: başarısız olmaları ödemeyi etkilememeli",
    )
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(payment_id=payment_id)


async def network_timeout(ctx: ScenarioContext) -> None:
    alice, bob, a, b = await ctx.setup_pair(INITIAL)
    key, body = new_key("net"), ctx.transfer_body(a, b, AMOUNT)
    try:
        await ctx.inject("payment", "delay_ms", ctx.timing.millis(3000))
        timed_out = await _attempt_with_timeout(ctx, alice, body, key)
    finally:
        await ctx.clear_faults()
    await ctx.step(
        "Instead of retrying, the client looks the payment up: GET /payments?account_id=A&payment_type=TRANSFER",
        "İstemci yeniden denemek yerine ödemeyi sorguluyor: GET /payments?account_id=A&payment_type=TRANSFER",
    )
    deadline = time.monotonic() + ctx.timing.balance_timeout
    while not (transfers := await ctx.list_payments(alice, a, "TRANSFER")):
        if time.monotonic() >= deadline:
            raise ScenarioError(
                "No transfer found: the request never reached the payment service",
                "Transfer bulunamadı: istek ödeme servisine hiç ulaşmadı",
            )
        await asyncio.sleep(ctx.timing.poll_interval)
    payment_id = str(transfers[0].get("id"))
    await ctx.step(
        f"Found payment {payment_id}; polling GET /payments/{payment_id}",
        f"{payment_id} ödemesi bulundu; GET /payments/{payment_id} ile izleniyor",
        payment_id=payment_id,
    )
    final = await ctx.wait_terminal(alice, payment_id)
    await _timeout_check(ctx, timed_out)
    await _single_transfer_for(ctx, alice, a, payment_id)
    await _transfer_outcome(ctx, alice, bob, a, b, final)
    ctx.summary.update(payment_id=payment_id)


SCENARIOS: dict[str, Scenario] = {
    s.id: s
    for s in (
        Scenario(
            "duplicate-request-timeout",
            "Duplicate request after timeout",
            "Zaman aşımı sonrası tekrar istek",
            "Payment responses are delayed 3 s; the client times out after 1 s and retries with the same "
            "Idempotency-Key. Exactly one transfer is executed and the retry is replayed.",
            "Ödeme yanıtları 3 sn gecikir; istemci 1 sn sonra zaman aşımına uğrar ve aynı Idempotency-Key ile "
            "yeniden dener. Tek bir transfer gerçekleşir ve tekrar istek saklanan yanıtı alır.",
            ("payment.delay_ms",),
            duplicate_request_timeout,
        ),
        Scenario(
            "payment-service-crash",
            "Payment service crash",
            "Ödeme servisi çökmesi",
            "The payment service crashes right after committing a transfer. After it is ready again the client "
            "retries with the same key and receives the original payment.",
            "Ödeme servisi transferi kaydettikten hemen sonra çöker. Servis tekrar hazır olunca istemci aynı "
            "anahtarla yeniden dener ve orijinal ödemeyi alır.",
            ("payment.crash_after_commit",),
            payment_service_crash,
        ),
        Scenario(
            "ledger-outage",
            "Ledger outage",
            "Defter servisi kesintisi",
            "The ledger is unavailable for 20 s. The payment waits in PROCESSING and completes once the ledger "
            "is back; the books stay balanced.",
            "Defter servisi 20 sn erişilemez. Ödeme PROCESSING durumunda bekler ve servis geri gelince tamamlanır; "
            "defter dengede kalır.",
            ("ledger.unavailable",),
            ledger_outage,
        ),
        Scenario(
            "kafka-interruption",
            "Kafka interruption",
            "Kafka kesintisi",
            "Outbox relays of payment, orchestrator, account and ledger cannot publish. Events accumulate in the "
            "transactional outbox and are delivered after recovery.",
            "Payment, orchestrator, account ve ledger outbox aktarıcıları yayın yapamaz. Olaylar transactional "
            "outbox'ta birikir ve kurtarma sonrası teslim edilir.",
            tuple(f"{s}.fail_publish" for s in KAFKA_SERVICES),
            kafka_interruption,
        ),
        Scenario(
            "duplicate-events",
            "Duplicate events",
            "Çift olaylar",
            "Every saga event is published twice. Idempotent consumers apply each one once: one ledger entry and "
            "correct balances.",
            "Her saga olayı iki kez yayımlanır. İdempotent tüketiciler her olayı bir kez uygular: tek defter kaydı "
            "ve doğru bakiyeler.",
            ("orchestrator.duplicate_publish", "account.duplicate_publish", "ledger.duplicate_publish"),
            duplicate_events,
        ),
        Scenario(
            "delayed-delivery",
            "Delayed event delivery",
            "Gecikmeli olay teslimi",
            "Account events are delayed by 4 s. The transfer still completes, only later; the latency is reported.",
            "Hesap olayları 4 sn geciktirilir. Transfer yine tamamlanır, yalnızca daha geç; gecikme raporlanır.",
            ("account.outbox_delay_ms",),
            delayed_delivery,
        ),
        Scenario(
            "fraud-rejection",
            "Fraud rejection",
            "Dolandırıcılık reddi",
            "The fraud service rejects the transfer. The payment fails and no money moves.",
            "Dolandırıcılık servisi transferi reddeder. Ödeme başarısız olur ve para hareket etmez.",
            ("fraud.force_fraud_decision",),
            fraud_rejection,
        ),
        Scenario(
            "concurrent-withdrawals",
            "Concurrent withdrawals",
            "Eşzamanlı çekimler",
            "10 concurrent withdrawals of 200 against a balance of 1000: exactly 5 succeed, 5 fail with "
            "INSUFFICIENT_FUNDS and the balance never goes negative.",
            "1000 bakiyeye karşı eşzamanlı 10 adet 200'lük çekim: tam 5'i başarılı, 5'i INSUFFICIENT_FUNDS ile "
            "başarısız olur ve bakiye asla negatife düşmez.",
            (),
            concurrent_withdrawals,
        ),
        Scenario(
            "saga-failure",
            "Saga failure and compensation",
            "Saga hatası ve telafi",
            "Fund capture fails after the ledger posting. The saga reverses the posting (REV-) and releases the "
            "reservation; balances are restored.",
            "Fon tahsili defter kaydından sonra başarısız olur. Saga kaydı ters çevirir (REV-) ve rezervasyonu "
            "serbest bırakır; bakiyeler eski haline döner.",
            ("account.fail_capture",),
            saga_failure,
        ),
        Scenario(
            "notification-failure",
            "Notification failure",
            "Bildirim hatası",
            "The notification service fails to process events. Payments still complete.",
            "Bildirim servisi olayları işleyemez. Ödemeler yine tamamlanır.",
            ("notification.fail_processing",),
            notification_failure,
        ),
        Scenario(
            "network-timeout",
            "Network timeout without retry",
            "Yeniden denemesiz ağ zaman aşımı",
            "The client times out and, instead of retrying, finds the payment through the list API and polls it. "
            "Exactly one transfer exists.",
            "İstemci zaman aşımına uğrar ve yeniden denemek yerine ödemeyi liste API'siyle bulup izler. Tek bir "
            "transfer vardır.",
            ("payment.delay_ms",),
            network_timeout,
        ),
    )
}
