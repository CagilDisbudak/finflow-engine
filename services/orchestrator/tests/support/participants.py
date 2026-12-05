"""Simulated saga participants (account, ledger, fraud, payment, notification) for end-to-end tests.

Uçtan uca testler için simüle saga katılımcıları.

They follow the participant contract of the real services: inbox de-duplication by ``event_id`` and
idempotency by natural key (``operation_id``, ``reference``, ``payment_id``) – a re-sent command (new event
id, identical payload) re-emits the original outcome as a *new* reply event.
Gerçek servislerin sözleşmesine uyarlar: ``event_id`` ile tekilleştirme ve doğal anahtarla idempotentlik.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from finflow_common.events.catalog import topic_for
from finflow_common.events.envelope import EventEnvelope, new_event
from finflow_common.events.schemas import (
    CaptureFundsCommand,
    CreditFundsCommand,
    EvaluatePaymentCommand,
    FraudDecision,
    PaymentStatus,
    PaymentType,
    PostLedgerEntryCommand,
    PostLedgerReversalCommand,
    ReleaseFundsCommand,
    ReserveFundsCommand,
    ReviewDecision,
    TransitionPaymentStatusCommand,
    ValidatePaymentCommand,
    ledger_reference,
    reversal_operation_id,
    reversal_reference,
    system_cash_ref,
)

NS = uuid.UUID("6f1c3c2e-8f43-4c55-9a3c-2d1f0e9b7a10")
ZERO = Decimal("0")

#: Payment lifecycle of ARCHITECTURE §5 (the fake payment service enforces it). / Ödeme yaşam döngüsü.
ALLOWED: dict[PaymentStatus, set[PaymentStatus]] = {
    PaymentStatus.CREATED: {PaymentStatus.VALIDATING, PaymentStatus.CANCELLED},
    PaymentStatus.VALIDATING: {PaymentStatus.FRAUD_CHECK, PaymentStatus.FAILED, PaymentStatus.CANCELLED},
    PaymentStatus.FRAUD_CHECK: {PaymentStatus.FUNDS_RESERVED, PaymentStatus.PROCESSING, PaymentStatus.FAILED,
                                PaymentStatus.CANCELLED},
    PaymentStatus.FUNDS_RESERVED: {PaymentStatus.PROCESSING, PaymentStatus.FAILED, PaymentStatus.CANCELLED},
    PaymentStatus.PROCESSING: {PaymentStatus.COMPLETED, PaymentStatus.FAILED},
    PaymentStatus.COMPLETED: {PaymentStatus.REVERSING},
    PaymentStatus.REVERSING: {PaymentStatus.REVERSED, PaymentStatus.COMPLETED},
    PaymentStatus.FAILED: set(),
    PaymentStatus.CANCELLED: set(),
    PaymentStatus.REVERSED: set(),
}


def _reply(producer: str, cmd: EventEnvelope, event_type: str, payload: dict[str, Any]) -> EventEnvelope:
    return new_event(event_type, payload, producer=producer, key=cmd.key, correlation_id=cmd.correlation_id,
                     causation_id=cmd.event_id)


class Participant:
    producer = "participant"

    def __init__(self) -> None:
        self._seen: set[uuid.UUID] = set()
        self.received: list[EventEnvelope] = []

    def handle(self, env: EventEnvelope) -> list[EventEnvelope]:
        if env.event_id in self._seen:  # inbox: duplicate delivery of the same event id
            return []
        self._seen.add(env.event_id)
        self.received.append(env)
        return self._handle(env)

    def _handle(self, env: EventEnvelope) -> list[EventEnvelope]:  # pragma: no cover - abstract
        raise NotImplementedError

    def reply(self, cmd: EventEnvelope, event_type: str, payload: dict[str, Any]) -> EventEnvelope:
        return _reply(self.producer, cmd, event_type, payload)

    def commands(self, event_type: str) -> list[EventEnvelope]:
        return [e for e in self.received if e.event_type == event_type]


# ------------------------------------------------------------------------------------- account
@dataclass
class FakeAccount:
    account_id: uuid.UUID
    customer_id: uuid.UUID
    currency: str
    account_type: str = "CHECKING"
    status: str = "ACTIVE"
    available: Decimal = ZERO
    reserved: Decimal = ZERO
    initial: Decimal = ZERO


@dataclass
class Reservation:
    operation_id: str
    payment_id: uuid.UUID
    account_id: uuid.UUID
    amount: Decimal
    currency: str
    status: str = "RESERVED"
    destination_account_id: uuid.UUID | None = None


class FakeAccountService(Participant):
    producer = "account-service"

    def __init__(self) -> None:
        super().__init__()
        self.accounts: dict[uuid.UUID, FakeAccount] = {}
        self.reservations: dict[str, Reservation] = {}
        self.reservation_failures: dict[str, dict[str, Any]] = {}
        self.credits: dict[str, dict[str, Any]] = {}
        self.fail_validation: set[uuid.UUID] = set()
        self.fail_reserve: set[str] = set()
        self.fail_capture: set[str] = set()
        self.fail_credit: set[str] = set()

    def open(self, customer_id: uuid.UUID, currency: str = "USD", balance: Decimal = ZERO,
             account_type: str = "CHECKING") -> uuid.UUID:
        account_id = uuid.uuid4()
        self.accounts[account_id] = FakeAccount(account_id, customer_id, currency, account_type,
                                                available=balance, initial=balance)
        return account_id

    def _snapshot(self, account: FakeAccount) -> dict[str, Any]:
        return {"account_id": account.account_id, "customer_id": account.customer_id, "currency": account.currency,
                "status": account.status, "account_type": account.account_type}

    def _handle(self, env: EventEnvelope) -> list[EventEnvelope]:
        return {
            "account.validate_payment": self._validate,
            "account.reserve_funds": self._reserve,
            "account.release_funds": self._release,
            "account.capture_funds": self._capture,
            "account.credit_funds": self._credit,
        }[env.event_type](env)

    def _validate(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = ValidatePaymentCommand.model_validate(env.payload)
        base = {"saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step}
        if cmd.payment_id in self.fail_validation:
            return [self.reply(env, "account.validation_failed",
                               {**base, "reason_code": "ACCOUNT_NOT_ACTIVE", "reason": "Account is frozen"})]
        snapshots: dict[str, Any] = {}
        for role, account_id in (("source", cmd.source_account_id), ("destination", cmd.destination_account_id)):
            if account_id is None:
                continue
            account = self.accounts.get(account_id)
            if account is None:
                return [self.reply(env, "account.validation_failed",
                                   {**base, "reason_code": "NOT_FOUND", "reason": f"{role} account not found"})]
            if account.currency != cmd.currency:
                return [self.reply(env, "account.validation_failed",
                                   {**base, "reason_code": "CURRENCY_MISMATCH", "reason": "Currency mismatch"})]
            snapshots[role] = self._snapshot(account)
        return [self.reply(env, "account.validated", {**base, **snapshots})]

    def _reserve(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = ReserveFundsCommand.model_validate(env.payload)
        base = {"saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step,
                "operation_id": cmd.operation_id, "account_id": cmd.account_id}
        if cmd.operation_id in self.reservation_failures:  # idempotent re-emit of the original failure
            failure = self.reservation_failures[cmd.operation_id]
            return [self.reply(env, "funds.reservation_failed", {**base, **failure})]
        existing = self.reservations.get(cmd.operation_id)
        account = self.accounts.get(cmd.account_id)
        if existing is None:
            if cmd.operation_id in self.fail_reserve or account is None or account.available < cmd.amount:
                failure = {"reason_code": "INSUFFICIENT_FUNDS", "reason": "Insufficient available balance"}
                self.reservation_failures[cmd.operation_id] = failure
                return [self.reply(env, "funds.reservation_failed", {**base, **failure})]
            account.available -= cmd.amount
            account.reserved += cmd.amount
            existing = Reservation(cmd.operation_id, cmd.payment_id, cmd.account_id, cmd.amount, cmd.currency)
            self.reservations[cmd.operation_id] = existing
        assert account is not None
        return [self.reply(env, "funds.reserved", {
            **base, "reservation_id": uuid.uuid5(NS, cmd.operation_id), "amount": existing.amount,
            "currency": existing.currency, "available_balance_after": account.available})]

    def _release(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = ReleaseFundsCommand.model_validate(env.payload)
        res = self.reservations.get(cmd.operation_id)
        released = False
        if res is not None and res.status == "RESERVED":
            account = self.accounts[res.account_id]
            account.available += res.amount
            account.reserved -= res.amount
            res.status = "RELEASED"
            released = True
        elif res is not None and res.status == "RELEASED":
            released = True
        return [self.reply(env, "funds.released", {
            "saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step, "operation_id": cmd.operation_id,
            "account_id": res.account_id if res else None, "amount": res.amount if res else ZERO,
            "currency": res.currency if res else None, "released": released})]

    def _capture(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = CaptureFundsCommand.model_validate(env.payload)
        base = {"saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step,
                "operation_id": cmd.operation_id}
        res = self.reservations.get(cmd.operation_id)
        if res is None or res.status == "RELEASED":
            return [self.reply(env, "funds.capture_failed",
                               {**base, "reason_code": "RESERVATION_NOT_FOUND", "reason": "No active reservation"})]
        if res.status == "RESERVED":
            if cmd.operation_id in self.fail_capture:
                return [self.reply(env, "funds.capture_failed",
                                   {**base, "reason_code": "CAPTURE_FAILED", "reason": "Capture failed (simulated)"})]
            source = self.accounts[res.account_id]
            source.reserved -= res.amount
            if cmd.destination_account_id is not None:
                self.accounts[cmd.destination_account_id].available += res.amount
            res.status = "CAPTURED"
            res.destination_account_id = cmd.destination_account_id
        return [self.reply(env, "funds.captured", {
            **base, "source_account_id": res.account_id, "destination_account_id": res.destination_account_id,
            "amount": res.amount, "currency": res.currency})]

    def _credit(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = CreditFundsCommand.model_validate(env.payload)
        base = {"saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step,
                "operation_id": cmd.operation_id, "account_id": cmd.account_id}
        if cmd.operation_id not in self.credits:
            if cmd.operation_id in self.fail_credit or cmd.account_id not in self.accounts:
                return [self.reply(env, "funds.credit_failed",
                                   {**base, "reason_code": "CREDIT_FAILED", "reason": "Credit failed (simulated)"})]
            self.accounts[cmd.account_id].available += cmd.amount
            self.credits[cmd.operation_id] = {"amount": cmd.amount, "currency": cmd.currency}
        credit = self.credits[cmd.operation_id]
        return [self.reply(env, "funds.credited", {**base, **credit})]


# -------------------------------------------------------------------------------------- ledger
@dataclass
class FakeEntry:
    reference: str
    entry_id: uuid.UUID
    payment_id: uuid.UUID | None
    currency: str
    lines: list[tuple[str, str, Decimal]]
    reverses: str | None = None


class FakeLedgerService(Participant):
    producer = "ledger-service"

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[str, FakeEntry] = {}
        self.fail_post: set[str] = set()
        self.fail_reversal: set[str] = set()

    def _handle(self, env: EventEnvelope) -> list[EventEnvelope]:
        if env.event_type == "ledger.post_entry":
            return self._post(env)
        return self._reverse(env)

    def _posted(self, env: EventEnvelope, cmd: Any, entry: FakeEntry, entry_type: str) -> EventEnvelope:
        return self.reply(env, "ledger.posted", {
            "saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step, "entry_id": entry.entry_id,
            "reference": entry.reference, "entry_type": entry_type, "currency": entry.currency,
            "reverses_reference": entry.reverses, "posted_at": datetime.now(UTC),
            "lines": [{"account_ref": ref, "ledger_account_id": uuid.uuid5(NS, ref), "direction": d, "amount": a}
                      for ref, d, a in entry.lines]})

    def _failed(self, env: EventEnvelope, cmd: Any, code: str, reason: str) -> EventEnvelope:
        return self.reply(env, "ledger.posting_failed", {
            "saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step, "reference": cmd.reference,
            "reason_code": code, "reason": reason})

    def _post(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = PostLedgerEntryCommand.model_validate(env.payload)
        entry = self.entries.get(cmd.reference)
        if entry is None:
            if cmd.reference in self.fail_post:
                return [self._failed(env, cmd, "LEDGER_REJECTED", "Posting rejected (simulated)")]
            debits = sum((ln.amount for ln in cmd.lines if ln.direction == "DEBIT"), ZERO)
            credits = sum((ln.amount for ln in cmd.lines if ln.direction == "CREDIT"), ZERO)
            assert debits == credits, "unbalanced entry"
            entry = FakeEntry(cmd.reference, uuid.uuid4(), cmd.payment_id, cmd.currency,
                              [(ln.account_ref, str(ln.direction), ln.amount) for ln in cmd.lines])
            self.entries[cmd.reference] = entry
        return [self._posted(env, cmd, entry, str(cmd.entry_type))]

    def _reverse(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = PostLedgerReversalCommand.model_validate(env.payload)
        entry = self.entries.get(cmd.reference)
        if entry is None:
            original = self.entries.get(cmd.original_reference)
            if cmd.reference in self.fail_reversal:
                return [self._failed(env, cmd, "LEDGER_UNAVAILABLE", "Reversal rejected (simulated)")]
            if original is None:
                return [self._failed(env, cmd, "ORIGINAL_NOT_FOUND", "Original entry not found")]
            if any(e.reverses == original.reference for e in self.entries.values()):
                return [self._failed(env, cmd, "ALREADY_REVERSED", "Entry already reversed")]
            flipped = [(ref, "CREDIT" if d == "DEBIT" else "DEBIT", a) for ref, d, a in original.lines]
            entry = FakeEntry(cmd.reference, uuid.uuid4(), cmd.payment_id, original.currency, flipped,
                              reverses=original.reference)
            self.entries[cmd.reference] = entry
        return [self._posted(env, cmd, entry, "REVERSAL")]

    def balance(self, account_ref: str) -> Decimal:
        """Credit-normal balance (credits − debits). / Alacak bakiyeli hesap bakiyesi."""
        total = ZERO
        for entry in self.entries.values():
            for ref, direction, amount in entry.lines:
                if ref == account_ref:
                    total += amount if direction == "CREDIT" else -amount
        return total

    def trial_balance_ok(self) -> bool:
        debits = sum((a for e in self.entries.values() for _, d, a in e.lines if d == "DEBIT"), ZERO)
        credits = sum((a for e in self.entries.values() for _, d, a in e.lines if d == "CREDIT"), ZERO)
        return debits == credits


# --------------------------------------------------------------------------------------- fraud
class FakeFraudService(Participant):
    producer = "fraud-service"

    def __init__(self) -> None:
        super().__init__()
        self.decisions: dict[uuid.UUID, FraudDecision] = {}
        self.evaluated: dict[uuid.UUID, dict[str, Any]] = {}
        self.reviewed: set[uuid.UUID] = set()

    def _handle(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = EvaluatePaymentCommand.model_validate(env.payload)
        result = self.evaluated.get(cmd.payment_id)
        if result is None:
            decision = self.decisions.get(cmd.payment_id, FraudDecision.APPROVE)
            score, level = {FraudDecision.APPROVE: (12, "LOW"), FraudDecision.REVIEW: (61, "MEDIUM"),
                            FraudDecision.REJECT: (93, "CRITICAL")}[decision]
            result = {"assessment_id": uuid.uuid5(NS, f"assess:{cmd.payment_id}"), "risk_score": score,
                      "risk_level": level, "decision": decision,
                      "alert_id": uuid.uuid5(NS, f"alert:{cmd.payment_id}") if decision != FraudDecision.APPROVE
                      else None,
                      "saga_id": cmd.saga_id}
            self.evaluated[cmd.payment_id] = result
        return [self.reply(env, "fraud.checked", {**result, "payment_id": cmd.payment_id, "step": cmd.step})]

    def pending_reviews(self) -> list[uuid.UUID]:
        return [pid for pid, r in self.evaluated.items()
                if r["decision"] == FraudDecision.REVIEW and pid not in self.reviewed]

    def review(self, payment_id: uuid.UUID, decision: ReviewDecision, *, with_saga_id: bool = True) -> EventEnvelope:
        self.reviewed.add(payment_id)
        result = self.evaluated.get(payment_id, {})
        return new_event("fraud.reviewed", {
            "payment_id": payment_id, "alert_id": result.get("alert_id") or uuid.uuid4(),
            "saga_id": result.get("saga_id") if with_saga_id else None, "decision": decision,
            "reviewer_id": uuid.uuid4(), "notes": "reviewed in test", "reviewed_at": datetime.now(UTC),
        }, producer=self.producer, key=str(payment_id))


# ------------------------------------------------------------------------------------- payment
@dataclass
class PaymentRecord:
    payment_id: uuid.UUID
    payment_type: PaymentType
    initiator_id: uuid.UUID
    amount: Decimal
    currency: str
    source_account_id: uuid.UUID | None
    destination_account_id: uuid.UUID | None


class FakePaymentService(Participant):
    producer = "payment-service"

    def __init__(self) -> None:
        super().__init__()
        self.records: dict[uuid.UUID, PaymentRecord] = {}
        self.status: dict[uuid.UUID, PaymentStatus] = {}
        self.history: dict[uuid.UUID, list[PaymentStatus]] = {}
        self.commands_by_payment: dict[uuid.UUID, list[TransitionPaymentStatusCommand]] = {}
        self.errors: list[str] = []

    def create(self, record: PaymentRecord) -> None:
        self.records[record.payment_id] = record
        self.status[record.payment_id] = PaymentStatus.CREATED
        self.history[record.payment_id] = [PaymentStatus.CREATED]

    def _handle(self, env: EventEnvelope) -> list[EventEnvelope]:
        cmd = TransitionPaymentStatusCommand.model_validate(env.payload)
        self.commands_by_payment.setdefault(cmd.payment_id, []).append(cmd)
        current = self.status.get(cmd.payment_id)
        if current is None:
            self.errors.append(f"unknown payment {cmd.payment_id}")
        elif cmd.to_status == current:
            pass  # idempotent no-op
        elif cmd.to_status in ALLOWED[current]:
            self.status[cmd.payment_id] = cmd.to_status
            self.history[cmd.payment_id].append(cmd.to_status)
        else:
            self.errors.append(f"{cmd.payment_id}: illegal {current} -> {cmd.to_status}")
        return []

    # events published by the payment service / ödeme servisinin yayımladığı olaylar
    def requested(self, payment_id: uuid.UUID) -> EventEnvelope:
        r = self.records[payment_id]
        return new_event("payment.requested", {
            "payment_id": r.payment_id, "payment_type": r.payment_type, "initiator_id": r.initiator_id,
            "source_account_id": r.source_account_id, "destination_account_id": r.destination_account_id,
            "amount": r.amount, "currency": r.currency, "description": "test payment",
            "requested_at": datetime.now(UTC)}, producer=self.producer, key=str(payment_id),
            correlation_id=f"corr-{payment_id}")

    def cancellation(self, payment_id: uuid.UUID) -> EventEnvelope:
        return new_event("payment.cancellation_requested", {
            "payment_id": payment_id, "requested_by": self.records[payment_id].initiator_id,
            "reason": "customer changed their mind"}, producer=self.producer, key=str(payment_id))

    def reversal(self, payment_id: uuid.UUID) -> EventEnvelope:
        r = self.records[payment_id]
        if self.status.get(payment_id) == PaymentStatus.COMPLETED:
            self.status[payment_id] = PaymentStatus.REVERSING
            self.history[payment_id].append(PaymentStatus.REVERSING)
        return new_event("payment.reversal_requested", {
            "payment_id": r.payment_id, "payment_type": r.payment_type, "requested_by": uuid.uuid4(),
            "reason": "operator reversal", "initiator_id": r.initiator_id, "source_account_id": r.source_account_id,
            "destination_account_id": r.destination_account_id, "amount": r.amount, "currency": r.currency,
            "ledger_reference": ledger_reference(payment_id)}, producer=self.producer, key=str(payment_id))


class FakeNotificationService(Participant):
    producer = "notification-service"

    def _handle(self, env: EventEnvelope) -> list[EventEnvelope]:
        return []

    def templates_for(self, payment_id: uuid.UUID) -> list[tuple[str, str]]:
        return [(e.payload["template"], e.payload["customer_id"]) for e in self.received
                if e.payload.get("payment_id") == str(payment_id)]


# --------------------------------------------------------------------------------------- world
@dataclass
class DeliveryPolicy:
    """Network misbehaviour applied to participant replies. / Katılımcı yanıtlarına uygulanan ağ sorunları."""

    duplicate_rate: float = 0.0  # same event id delivered twice (broker redelivery)
    redeliver_rate: float = 0.0  # same outcome re-emitted with a new event id
    drop_rate: float = 0.0       # reply lost (recovery must re-send the command)
    max_drops: int = 0


@dataclass
class World:
    """All simulated participants plus delivery policy and money invariants. / Tüm simüle katılımcılar."""

    seed: int = 0
    policy: DeliveryPolicy = field(default_factory=DeliveryPolicy)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.accounts = FakeAccountService()
        self.ledger = FakeLedgerService()
        self.fraud = FakeFraudService()
        self.payments = FakePaymentService()
        self.notifications = FakeNotificationService()
        self.published: list[EventEnvelope] = []
        self.saga_events: list[EventEnvelope] = []
        self.audit_events: list[EventEnvelope] = []
        self.drops = 0
        self.review_plan: dict[uuid.UUID, ReviewDecision] = {}

    # ---------------------------------------------------------------------------- set-up
    def new_payment(self, payment_type: PaymentType | str, *, amount: str = "100.00", balance: str = "500.00",
                    currency: str = "USD", same_owner: bool = False) -> PaymentRecord:
        payment_type = PaymentType(payment_type)
        payer, payee = uuid.uuid4(), uuid.uuid4()
        if same_owner:
            payee = payer
        src = dst = None
        if payment_type in (PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND,
                            PaymentType.WITHDRAWAL):
            src = self.accounts.open(payer, currency, Decimal(balance))
        if payment_type in (PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND):
            dst = self.accounts.open(payee, currency, ZERO,
                                     "WALLET" if payment_type == PaymentType.WALLET_TRANSFER else "CHECKING")
        if payment_type == PaymentType.DEPOSIT:
            dst = self.accounts.open(payer, currency, ZERO)
        record = PaymentRecord(uuid.uuid4(), payment_type, payer, Decimal(amount), currency, src, dst)
        self.payments.create(record)
        return record

    # --------------------------------------------------------------------------- routing
    def route(self, env: EventEnvelope) -> list[EventEnvelope]:
        """Deliver one orchestrator-published message; return the replies after the delivery policy."""
        self.published.append(env)
        topic = topic_for(env.event_type)
        if topic == "account.commands":
            replies = self.accounts.handle(env)
        elif topic == "ledger.commands":
            replies = self.ledger.handle(env)
        elif topic == "fraud.commands":
            replies = self.fraud.handle(env)
        elif topic == "payment.commands":
            replies = self.payments.handle(env)
        elif topic == "notification.requested":
            replies = self.notifications.handle(env)
        elif topic == "saga.state_changed":
            self.saga_events.append(env)
            replies = []
        elif topic == "audit.recorded":
            self.audit_events.append(env)
            replies = []
        else:  # pragma: no cover - unexpected topic
            raise AssertionError(f"unexpected topic {topic}")
        delivered: list[EventEnvelope] = []
        for reply in replies:
            delivered.extend(self._apply_policy(reply))
        return delivered

    def _apply_policy(self, reply: EventEnvelope) -> list[EventEnvelope]:
        p = self.policy
        if self.drops < p.max_drops and self.rng.random() < p.drop_rate:
            self.drops += 1
            return []
        out = [reply]
        if self.rng.random() < p.duplicate_rate:
            out.append(reply)
        if self.rng.random() < p.redeliver_rate:
            out.append(reply.model_copy(update={"event_id": uuid.uuid4()}))
        return out

    def due_reviews(self) -> list[EventEnvelope]:
        return [self.fraud.review(pid, self.review_plan[pid]) for pid in self.fraud.pending_reviews()
                if pid in self.review_plan]

    # ------------------------------------------------------------------------ invariants
    def commands_for(self, payment_id: uuid.UUID, event_type: str) -> list[EventEnvelope]:
        return [e for e in self.published if e.event_type == event_type and e.payload.get("payment_id") ==
                str(payment_id)]

    def assert_money_consistent(self) -> None:
        """Operational balances equal the ledger once every saga is terminal (no in-flight money).

        Tüm sagalar bittiğinde operasyonel bakiyeler defterle eşittir:
        posted ⇒ captured/credited or reversed;  reserved ⇒ captured or released.
        """
        assert self.ledger.trial_balance_ok()
        for account in self.accounts.accounts.values():
            moved = account.available + account.reserved - account.initial
            ledger = self.ledger.balance(str(account.account_id))
            assert moved == ledger, f"account {account.account_id}: ops moved {moved} != ledger {ledger}"
            assert account.reserved == ZERO, f"account {account.account_id} still holds {account.reserved}"
        for res in self.accounts.reservations.values():
            assert res.status in {"CAPTURED", "RELEASED"}, f"reservation {res.operation_id} left {res.status}"
        assert not self.payments.errors, self.payments.errors

    def assert_payment_outcome(self, record: PaymentRecord, expected: PaymentStatus) -> None:
        pid = record.payment_id
        assert self.payments.status[pid] == expected, (pid, self.payments.history[pid])
        pay_ref, rev_ref = ledger_reference(pid), reversal_reference(pid)
        posted, reversed_ = pay_ref in self.ledger.entries, rev_ref in self.ledger.entries
        settled = self._settled(record)
        if expected == PaymentStatus.COMPLETED:
            assert posted and settled and not reversed_
        elif expected in (PaymentStatus.FAILED, PaymentStatus.CANCELLED):
            # Nothing moved, or everything that moved was undone. / Hiçbir şey taşınmadı ya da geri alındı.
            assert not settled
            assert (not posted) or reversed_
            assert self.accounts.reservations.get(str(pid)) is None or \
                self.accounts.reservations[str(pid)].status == "RELEASED"
        elif expected == PaymentStatus.REVERSED:
            assert posted and reversed_

    def _settled(self, record: PaymentRecord) -> bool:
        op = str(record.payment_id)
        if record.payment_type == PaymentType.DEPOSIT:
            return op in self.accounts.credits
        res = self.accounts.reservations.get(op)
        return res is not None and res.status == "CAPTURED"

    def reversal_settled(self, record: PaymentRecord) -> bool:
        op = reversal_operation_id(record.payment_id)
        if record.payment_type == PaymentType.WITHDRAWAL:
            return op in self.accounts.credits
        res = self.accounts.reservations.get(op)
        return res is not None and res.status == "CAPTURED"

    def cash_balance(self, currency: str = "USD") -> Decimal:
        return self.ledger.balance(system_cash_ref(currency))
