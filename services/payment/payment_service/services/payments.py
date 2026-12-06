"""Payment application service: transfers, deposits, withdrawals, refunds, reversals, cancellation, queries.

Ödeme uygulama servisi: transfer, para yatırma/çekme, iade, ters kayıt, iptal ve sorgular.

Every state change happens in one PostgreSQL transaction together with its status history, outbox events
(``payment.*`` + ``audit.recorded``) and – for money-moving POSTs – the idempotency record.
Her durum değişikliği; durum geçmişi, outbox olayları ve idempotency kaydıyla birlikte tek bir PostgreSQL
işleminde gerçekleşir.

Request-time checks use the ``account_directory`` projection (falling back to the Account Service).
Balances are NOT checked here: the saga's fund reservation is the double-spend guard.
Bakiye burada kontrol edilmez: çift harcamaya karşı koruma saga'nın fon rezervasyonudur.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.chaos import Chaos
from finflow_common.context import get_correlation_id
from finflow_common.errors import ApiError, ErrorCode, NotFound, PermissionDenied
from finflow_common.events.schemas import PaymentStatus, PaymentType, Role
from finflow_common.logging import get_logger
from finflow_common.money import format_amount
from finflow_common.outbox.sqlalchemy import Messaging
from payment_service import SERVICE_NAME
from payment_service.config import Settings
from payment_service.domain import rules
from payment_service.domain.state_machine import CANCELLATION_REQUEST_STATUSES
from payment_service.models import FxQuote, Payment
from payment_service.repositories import PaymentListCriteria, PaymentRepository
from payment_service.services import events
from payment_service.services import fx as fx_service
from payment_service.services.accounts import AccountInfo, AccountResolver
from payment_service.services.idempotency import IdempotencyScope, IdempotencyService, IdempotentResult
from payment_service.services.lifecycle import PaymentLifecycle
from payment_service.views import PaymentDetailView, PaymentView, payment_json

log = get_logger(__name__)

DEPOSIT_ROLES = frozenset({Role.CUSTOMER, Role.OPERATOR, Role.ADMIN})
STAFF_WRITE_ROLES = frozenset({Role.OPERATOR, Role.ADMIN})


def crash_after_commit(chaos: Chaos | None) -> None:
    """Chaos fault ``crash_after_commit``: exit right after COMMIT, before the HTTP response is sent.

    Chaos hatası: COMMIT'ten hemen sonra, HTTP yanıtı gönderilmeden süreci sonlandırır. The client then
    retries with the same Idempotency-Key and receives the stored response (no duplicate payment).
    Only effective when ``CHAOS_ENABLED=true`` (``Chaos.enabled``). / Yalnızca CHAOS_ENABLED iken etkindir.
    """
    if chaos is not None and chaos.enabled and chaos.active("crash_after_commit"):
        log.critical("chaos_crash_after_commit")
        os._exit(1)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class RequestContext:
    principal: Principal
    ip: str | None = None

    @property
    def actor(self) -> str:
        return rules.actor_label(self.principal.role, self.principal.user_id)


class PaymentApplicationService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: Settings,
        accounts: AccountResolver,
        idempotency: IdempotencyService,
        lifecycle: PaymentLifecycle,
        messaging: Messaging,
        chaos: Chaos | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.accounts = accounts
        self.idempotency = idempotency
        self.lifecycle = lifecycle
        self.messaging = messaging
        self.chaos = chaos

    # ================================================================== FX rate book and quotes
    def fx_rates(self) -> dict[str, Any]:
        with self.session_factory() as session:
            return fx_service.rates_view(session, self.settings.fx_spread_bps)

    def create_fx_quote(self, ctx: RequestContext, *, source_currency: str, destination_currency: str,
                        amount: Decimal) -> dict[str, Any]:
        """Price a cross-currency amount for the calling customer. / Müşteri için dövizli tutarı fiyatlar."""
        self._require_customer(ctx.principal, "Only customers can request FX quotes")
        with self.session_factory() as session, session.begin():
            row = fx_service.create_quote(
                session, customer_id=ctx.principal.user_id, source_currency=source_currency,
                destination_currency=destination_currency, amount=amount, spread_bps=self.settings.fx_spread_bps,
                ttl_seconds=self.settings.fx_quote_ttl_seconds, now=utcnow())
            session.flush()
            return fx_service.quote_view(row)

    def set_fx_rate(self, ctx: RequestContext, currency: str, mid_rate: Decimal) -> dict[str, Any]:
        """Admin changes a mid rate (audited). / Yönetici orta kuru değiştirir (denetlenir)."""
        with self.session_factory() as session, session.begin():
            old = fx_service.current_rates(session).get(currency)
            row = fx_service.set_rate(session, currency, mid_rate, actor=ctx.actor, now=utcnow())
            self.messaging.add(session, audit_event(
                service=SERVICE_NAME, action="fx.rate.update", resource_type="fx_rate", resource_id=row.currency,
                principal=ctx.principal, ip=ctx.ip,
                details={"currency": row.currency, "old_mid_per_usd": f"{old:f}" if old is not None else None,
                         "new_mid_per_usd": f"{row.mid_per_usd:f}"}))
            session.flush()
            return fx_service.rates_view(session, self.settings.fx_spread_bps)

    # ================================================================== creation (idempotent)
    def create_transfer(
        self,
        ctx: RequestContext,
        scope: IdempotencyScope,
        *,
        source_account_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        destination_account_id: uuid.UUID | None = None,
        destination_account_number: str | None = None,
        description: str | None = None,
        scheduled_for: datetime | None = None,
        fx_quote_id: uuid.UUID | None = None,
    ) -> IdempotentResult:
        """Account → account (or wallet → wallet) transfer, optionally scheduled; cross-currency transfers need a
        valid FX quote. / Transfer oluşturur; dövizli transfer geçerli bir kur teklifi ister."""
        self._require_customer(ctx.principal, "Only customers can create transfers")
        scheduled = self._normalize_schedule(scheduled_for)

        def work(session: Session) -> tuple[int, dict[str, Any], uuid.UUID]:
            source = self._owned_account(session, ctx.principal, source_account_id, "Source account")
            self._check_currency(source, currency, "source")
            self._check_active(source, "Source account")
            if destination_account_id is not None:
                destination = self.accounts.by_id(session, destination_account_id)
            else:
                assert destination_account_number is not None
                destination = self.accounts.by_number(session, destination_account_number)
            if destination is None:
                raise NotFound("Destination account")
            if destination.account_id == source.account_id:
                raise ApiError(ErrorCode.VALIDATION_ERROR, "Source and destination accounts must differ")
            self._check_active(destination, "Destination account")
            quote = None
            if destination.currency != source.currency:
                if scheduled is not None:
                    raise ApiError(ErrorCode.BUSINESS_RULE_VIOLATION,
                                   "Cross-currency transfers cannot be scheduled (FX quotes expire)",
                                   details={"source_currency": source.currency,
                                            "destination_currency": destination.currency})
                if fx_quote_id is None:
                    raise ApiError(ErrorCode.FX_QUOTE_REQUIRED,
                                   "A cross-currency transfer needs an FX quote (POST /api/v1/payments/fx/quotes)",
                                   details={"source_currency": source.currency,
                                            "destination_currency": destination.currency})
                quote = fx_service.consume_quote(
                    session, fx_quote_id, customer_id=ctx.principal.user_id, source_currency=source.currency,
                    destination_currency=destination.currency, amount=amount, now=utcnow())
            elif fx_quote_id is not None:
                raise ApiError(ErrorCode.VALIDATION_ERROR, "fx_quote_id is only allowed for cross-currency transfers")
            payment = self._new_payment(
                session, ctx, rules.transfer_type(source.account_type, destination.account_type),
                source_account_id=source.account_id, destination_account_id=destination.account_id,
                amount=amount, currency=source.currency, description=description, scheduled_for=scheduled,
                fx_quote=quote,
            )
            extra: dict[str, Any] = {"scheduled_for": scheduled.isoformat() if scheduled else None}
            if quote is not None:
                extra.update({"fx_quote_id": str(quote.id), "fx_rate": f"{quote.rate:f}",
                              "destination_amount": format_amount(quote.destination_amount),
                              "destination_currency": quote.destination_currency})
            self._audit(session, ctx, "payment.transfer.create", payment, extra)
            return 202, payment_json(payment), payment.id

        return self.idempotency.execute(scope, work)

    def create_deposit(self, ctx: RequestContext, scope: IdempotencyScope, *, account_id: uuid.UUID,
                       amount: Decimal, currency: str, description: str | None = None) -> IdempotentResult:
        """Simulated cash-in. Customers: own account, ≤ limit; OPERATOR/ADMIN: any account.

        Simüle para yatırma. Müşteri: kendi hesabı ve limit dahilinde; OPERATOR/ADMIN: her hesap.
        """
        if not ctx.principal.has_role(*DEPOSIT_ROLES):
            raise PermissionDenied()

        def work(session: Session) -> tuple[int, dict[str, Any], uuid.UUID]:
            if ctx.principal.is_customer:
                account = self._owned_account(session, ctx.principal, account_id, "Account")
                limit = self.settings.customer_deposit_limit
                if amount > limit:
                    raise ApiError(ErrorCode.BUSINESS_RULE_VIOLATION,
                                   f"Customer deposits are limited to {format_amount(limit)} per deposit",
                                   details={"limit": format_amount(limit)})
            else:
                found = self.accounts.by_id(session, account_id)
                if found is None:
                    raise NotFound("Account")
                account = found
            self._check_currency(account, currency, "account")
            self._check_active(account, "Account")
            payment = self._new_payment(session, ctx, PaymentType.DEPOSIT, source_account_id=None,
                                        destination_account_id=account.account_id, amount=amount,
                                        currency=account.currency, description=description)
            self._audit(session, ctx, "payment.deposit.create", payment)
            return 202, payment_json(payment), payment.id

        return self.idempotency.execute(scope, work)

    def create_withdrawal(self, ctx: RequestContext, scope: IdempotencyScope, *, account_id: uuid.UUID,
                          amount: Decimal, currency: str, description: str | None = None) -> IdempotentResult:
        """Simulated cash-out from the customer's own account. / Müşterinin kendi hesabından para çekme."""
        self._require_customer(ctx.principal, "Only customers can create withdrawals")

        def work(session: Session) -> tuple[int, dict[str, Any], uuid.UUID]:
            account = self._owned_account(session, ctx.principal, account_id, "Account")
            self._check_currency(account, currency, "account")
            self._check_active(account, "Account")
            payment = self._new_payment(session, ctx, PaymentType.WITHDRAWAL, source_account_id=account.account_id,
                                        destination_account_id=None, amount=amount, currency=account.currency,
                                        description=description)
            self._audit(session, ctx, "payment.withdrawal.create", payment)
            return 202, payment_json(payment), payment.id

        return self.idempotency.execute(scope, work)

    def refund(self, ctx: RequestContext, scope: IdempotencyScope, payment_id: uuid.UUID, *, amount: Decimal,
               reason: str | None = None) -> IdempotentResult:
        """Full or partial refund by the recipient (INV-13: Σ refunds ≤ original amount).

        Alıcı tarafından tam veya kısmi iade (INV-13: iadeler toplamı ≤ asıl tutar).
        The original row is locked ``FOR UPDATE`` so concurrent refunds are serialised; ``refunded_amount``
        is incremented now and decremented if the refund later fails, is cancelled or reversed.
        Asıl satır kilitlenir; eşzamanlı iadeler sıraya girer.
        """
        self._require_customer(ctx.principal, "Only the recipient can refund a payment")

        def work(session: Session) -> tuple[int, dict[str, Any], uuid.UUID]:
            original = PaymentRepository(session).get(payment_id, lock=True)
            if original is None:
                raise NotFound("Payment")
            recipient = (self.accounts.by_id(session, original.destination_account_id)
                         if original.destination_account_id else None)
            if recipient is None or recipient.customer_id != ctx.principal.user_id:
                if self._can_view(session, ctx.principal, original):
                    raise PermissionDenied("Only the recipient can refund this payment")
                raise NotFound("Payment")
            if PaymentType(original.payment_type) not in rules.REFUNDABLE_TYPES:
                raise ApiError(ErrorCode.BUSINESS_RULE_VIOLATION,
                               f"{original.payment_type} payments cannot be refunded")
            if original.is_fx:
                raise ApiError(ErrorCode.BUSINESS_RULE_VIOLATION,
                               "Cross-currency transfers cannot be refunded; ask an operator for a reversal",
                               details={"destination_currency": original.destination_currency})
            if original.status != PaymentStatus.COMPLETED.value:
                raise ApiError(ErrorCode.BUSINESS_RULE_VIOLATION, "Only completed payments can be refunded",
                               details={"status": original.status})
            if not rules.refund_fits(original.amount, original.refunded_amount, amount):
                remaining = rules.remaining_refundable(original.amount, original.refunded_amount)
                raise ApiError(ErrorCode.REFUND_EXCEEDS_ORIGINAL, "Refund exceeds the refundable amount",
                               details={"original_amount": format_amount(original.amount),
                                        "refunded_amount": format_amount(original.refunded_amount),
                                        "requested_amount": format_amount(amount),
                                        "remaining_amount": format_amount(remaining)})
            self._check_active(recipient, "Account")
            assert original.source_account_id is not None and original.destination_account_id is not None
            now = utcnow()
            original.refunded_amount = original.refunded_amount + amount
            original.updated_at = now
            refund = self._new_payment(
                session, ctx, PaymentType.REFUND, source_account_id=original.destination_account_id,
                destination_account_id=original.source_account_id, amount=amount, currency=original.currency,
                description=reason or f"Refund of payment {original.id}", original_payment_id=original.id, now=now,
            )
            self._audit(session, ctx, "payment.refund.create", refund, {"original_payment_id": str(original.id)})
            return 202, payment_json(refund), refund.id

        return self.idempotency.execute(scope, work)

    def reverse(self, ctx: RequestContext, scope: IdempotencyScope, payment_id: uuid.UUID, *,
                reason: str) -> IdempotentResult:
        """OPERATOR/ADMIN: COMPLETED and never refunded → REVERSING + ``payment.reversal_requested``.

        OPERATOR/ADMIN: COMPLETED ve hiç iade edilmemiş ödeme → REVERSING + ters kayıt talebi.
        """
        if not ctx.principal.has_role(*STAFF_WRITE_ROLES):
            raise PermissionDenied()

        def work(session: Session) -> tuple[int, dict[str, Any], uuid.UUID]:
            payment = PaymentRepository(session).get(payment_id, lock=True)
            if payment is None:
                raise NotFound("Payment")
            if not rules.can_reverse(payment.status, payment.refunded_amount):
                message = ("Payments with refunds cannot be reversed" if payment.status == PaymentStatus.COMPLETED
                           else "Only completed payments can be reversed")
                raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, message,
                               details={"status": payment.status,
                                        "refunded_amount": format_amount(payment.refunded_amount)})
            self.lifecycle.transition(session, payment, PaymentStatus.REVERSING, actor=ctx.actor,
                                      reason_code="REVERSAL_REQUESTED", reason=reason)
            self.messaging.add(session, events.reversal_requested(payment, requested_by=ctx.principal.user_id,
                                                                  reason=reason))
            self._audit(session, ctx, "payment.reverse", payment, {"reason": reason})
            return 202, payment_json(payment), payment.id

        return self.idempotency.execute(scope, work)

    # ================================================================== cancellation
    def cancel(self, ctx: RequestContext, payment_id: uuid.UUID, *, reason: str | None = None
               ) -> tuple[int, dict[str, Any]]:
        """Cancel per ARCHITECTURE §5. Returns ``(200, payment)`` or ``(202, payment)``; else ``409``.

        * ``CREATED`` and not dispatched (scheduled, saga not started) → ``CANCELLED`` directly (200).
        * dispatched ``CREATED``, ``VALIDATING``, ``FRAUD_CHECK``, ``FUNDS_RESERVED`` →
          ``cancellation_requested`` + ``payment.cancellation_requested`` (202); repeated requests are no-ops.
        * already ``CANCELLED`` → 200 (idempotent); anything else → ``409 PAYMENT_NOT_CANCELLABLE``.
        İptal kuralları ARCHITECTURE §5'e göredir.
        """
        changed = False
        with self.session_factory() as session, session.begin():
            payment = PaymentRepository(session).get(payment_id, lock=True)
            if payment is None or not self._can_view(session, ctx.principal, payment):
                raise NotFound("Payment")
            if not (payment.initiator_id == ctx.principal.user_id or ctx.principal.has_role(*STAFF_WRITE_ROLES)):
                raise PermissionDenied("Only the initiator or an operator can cancel this payment")
            status = PaymentStatus(payment.status)
            reason_code = "CANCELLED_BY_INITIATOR" if payment.initiator_id == ctx.principal.user_id \
                else "CANCELLED_BY_OPERATOR"
            if status is PaymentStatus.CANCELLED:
                code = 200
            elif status is PaymentStatus.CREATED and payment.dispatched_at is None:
                self.lifecycle.transition(session, payment, PaymentStatus.CANCELLED, actor=ctx.actor,
                                          reason_code=reason_code, reason=reason)
                self._audit(session, ctx, "payment.cancel", payment, {"mode": "CANCELLED", "reason": reason})
                code, changed = 200, True
            elif status in CANCELLATION_REQUEST_STATUSES or status is PaymentStatus.CREATED:
                if not payment.cancellation_requested:
                    payment.cancellation_requested = True
                    payment.updated_at = utcnow()
                    self.messaging.add(session, events.cancellation_requested(
                        payment, requested_by=ctx.principal.user_id, reason=reason))
                    self._audit(session, ctx, "payment.cancel", payment, {"mode": "REQUESTED", "reason": reason})
                    session.flush()
                    changed = True
                code = 202
            else:
                raise ApiError(ErrorCode.PAYMENT_NOT_CANCELLABLE, f"Payments in status {status} cannot be cancelled",
                               details={"status": status.value})
            body = payment_json(payment)
        if changed:
            crash_after_commit(self.chaos)
        return code, body

    # ================================================================== queries
    def get(self, ctx: RequestContext, payment_id: uuid.UUID) -> PaymentDetailView:
        with self.session_factory() as session, session.begin():
            repo = PaymentRepository(session)
            payment = repo.get(payment_id)
            if payment is None or not self._can_view(session, ctx.principal, payment):
                raise NotFound("Payment")
            return PaymentDetailView.build(payment, repo.history(payment.id))

    def list(self, ctx: RequestContext, criteria: PaymentListCriteria, *, page: int, page_size: int
             ) -> tuple[list[PaymentView], int]:
        """Customers see payments they initiated or that touch their accounts; staff see all.

        Müşteriler başlattıkları veya hesaplarına dokunan ödemeleri görür; personel hepsini görür.
        """
        if ctx.principal.is_customer:
            criteria.customer_id = ctx.principal.user_id
        with self.session_factory() as session:
            items, total = PaymentRepository(session).list(criteria, offset=(page - 1) * page_size, limit=page_size)
            return [PaymentView.from_model(p) for p in items], total

    # ================================================================== helpers
    @staticmethod
    def _require_customer(principal: Principal, message: str) -> None:
        if not principal.is_customer:
            raise PermissionDenied(message)

    def _normalize_schedule(self, scheduled_for: datetime | None) -> datetime | None:
        """Future ``scheduled_for`` → scheduled; past/now → immediate. / Gelecek tarih → zamanlanmış."""
        if scheduled_for is None:
            return None
        when = scheduled_for if scheduled_for.tzinfo else scheduled_for.replace(tzinfo=UTC)
        now = utcnow()
        if when <= now:
            return None
        if when > now + timedelta(days=self.settings.scheduled_max_horizon_days):
            raise ApiError(ErrorCode.VALIDATION_ERROR,
                           f"scheduled_for must be within {self.settings.scheduled_max_horizon_days} days")
        return when.astimezone(UTC)

    def _owned_account(self, session: Session, principal: Principal, account_id: uuid.UUID,
                       label: str) -> AccountInfo:
        """Customer's own account or ``404`` (no existence leak). / Müşterinin kendi hesabı yoksa 404."""
        account = self.accounts.by_id(session, account_id)
        if account is None or account.customer_id != principal.user_id:
            raise NotFound(label)
        return account

    @staticmethod
    def _check_currency(account: AccountInfo, currency: str, role: str) -> None:
        if account.currency != currency:
            raise ApiError(ErrorCode.CURRENCY_MISMATCH,
                           f"Request currency {currency} does not match the {role} account currency",
                           details={"request_currency": currency, f"{role}_currency": account.currency})

    @staticmethod
    def _check_active(account: AccountInfo, label: str) -> None:
        if not account.is_active:
            raise ApiError(ErrorCode.ACCOUNT_NOT_ACTIVE, f"{label} is not active",
                           details={"account_id": str(account.account_id), "status": account.status.value})

    def _can_view(self, session: Session, principal: Principal, payment: Payment) -> bool:
        """Object-level rule: staff see every payment; customers see initiated ones or ones touching their
        accounts. / Nesne düzeyi kural."""
        if principal.is_staff:
            return True
        if payment.initiator_id == principal.user_id:
            return True
        for account_id in (payment.source_account_id, payment.destination_account_id):
            if account_id is None:
                continue
            try:
                info = self.accounts.by_id(session, account_id)
            except ApiError as exc:
                log.warning("visibility_lookup_failed", account_id=str(account_id), error=exc.message)
                continue
            if info is not None and info.customer_id == principal.user_id:
                return True
        return False

    def _new_payment(
        self,
        session: Session,
        ctx: RequestContext,
        payment_type: PaymentType,
        *,
        source_account_id: uuid.UUID | None,
        destination_account_id: uuid.UUID | None,
        amount: Decimal,
        currency: str,
        description: str | None,
        scheduled_for: datetime | None = None,
        original_payment_id: uuid.UUID | None = None,
        now: datetime | None = None,
        fx_quote: FxQuote | None = None,
    ) -> Payment:
        """Insert a CREATED payment + first history row + ``payment.status_changed``; immediate payments also
        get ``payment.requested`` (scheduled ones are dispatched later by Celery beat).

        CREATED ödeme ekler; anlık ödemeler için ``payment.requested`` da yazılır (zamanlanmışlar sonra).
        """
        at = now or utcnow()
        payment = Payment(
            id=uuid.uuid4(), payment_type=payment_type.value, status=PaymentStatus.CREATED.value,
            initiator_id=ctx.principal.user_id, source_account_id=source_account_id,
            destination_account_id=destination_account_id, amount=amount, currency=currency,
            description=description, scheduled_for=scheduled_for,
            dispatched_at=None if scheduled_for else at, original_payment_id=original_payment_id,
            refunded_amount=Decimal("0"), cancellation_requested=False, correlation_id=get_correlation_id(),
            created_at=at, updated_at=at,
        )
        if fx_quote is not None:
            payment.destination_amount = fx_quote.destination_amount
            payment.destination_currency = fx_quote.destination_currency
            payment.fx_rate = fx_quote.rate
            payment.fx_mid_rate = fx_quote.mid_rate
            payment.fx_quote_id = fx_quote.id
        PaymentRepository(session).add(payment)
        self.lifecycle.record_creation(session, payment, actor=ctx.actor)
        if scheduled_for is None:
            self.messaging.add(session, events.payment_requested(payment, at))
        return payment

    def _audit(self, session: Session, ctx: RequestContext, action: str, payment: Payment,
               extra: dict[str, Any] | None = None) -> None:
        """``audit.recorded`` in the same transaction. / Aynı işlemde denetim kaydı."""
        details: dict[str, Any] = {
            "payment_type": payment.payment_type, "status": payment.status,
            "amount": format_amount(payment.amount), "currency": payment.currency,
            "source_account_id": str(payment.source_account_id) if payment.source_account_id else None,
            "destination_account_id": str(payment.destination_account_id) if payment.destination_account_id
            else None,
        }
        details.update(extra or {})
        self.messaging.add(session, audit_event(service=SERVICE_NAME, action=action, resource_type="payment",
                                                resource_id=payment.id, principal=ctx.principal, details=details,
                                                ip=ctx.ip))
