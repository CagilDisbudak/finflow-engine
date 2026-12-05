"""Kafka handlers ``(envelope, ctx) -> None`` of the fraud service. / Dolandırıcılık servisi Kafka işleyicileri.

Every handler is idempotent: the inbox (``processed_events``) drops re-delivered events and
``fraud.evaluate_payment`` is additionally idempotent per ``payment_id`` (re-sent commands carry new
event ids). / Tüm işleyiciler idempotenttir.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from finflow_common.chaos import Chaos
from finflow_common.events import EventEnvelope
from finflow_common.events.catalog import FRAUD_COMMANDS
from finflow_common.events.schemas import (
    AccountCreated,
    CustomerRegistered,
    EvaluatePaymentCommand,
    PaymentLifecycleEvent,
    PaymentRequested,
)
from finflow_common.logging import get_logger
from finflow_common.messaging import NonRetryableError, RetryableError
from finflow_common.messaging.consumer import Handler, MessageContext
from finflow_common.metrics import FRAUD_ASSESSMENTS
from fraud_service import SERVICE_NAME
from fraud_service.db import SessionLocal, messaging
from fraud_service.ml.model import get_default_model
from fraud_service.services import projections
from fraud_service.services.assessment import AssessmentService, ModelProvider

log = get_logger(__name__)

CONSUMER = SERVICE_NAME
TOPICS: list[str] = ["customer.registered", "account.created", "payment.requested", "payment.status_changed",
                     FRAUD_COMMANDS]


def _parse[T: BaseModel](model: type[T], env: EventEnvelope) -> T:
    try:
        return model.model_validate(env.payload)
    except ValidationError as exc:  # schema violation → DLQ / şema ihlali → DLQ
        raise NonRetryableError(f"invalid {env.event_type} payload: {exc.error_count()} error(s)") from exc


class FraudConsumers:
    def __init__(self, session_factory: sessionmaker[Session] = SessionLocal, *, chaos: Chaos | None = None,
                 model_provider: ModelProvider = get_default_model) -> None:
        self.session_factory = session_factory
        self.chaos = chaos
        self.assessments = AssessmentService(model_provider, chaos)

    def handlers(self) -> dict[str, Handler]:
        return {
            "customer.registered": self.on_customer_registered,
            "account.created": self.on_account_created,
            "payment.requested": self.on_payment_requested,
            "payment.status_changed": self.on_payment_status_changed,
            "fraud.evaluate_payment": self.on_evaluate_payment,
        }

    # --------------------------------------------------------------------------------- helpers
    def _guard(self) -> None:
        if self.chaos is not None and self.chaos.active("unavailable"):
            raise RetryableError("fraud-service unavailable (simulated)")

    def _project(self, env: EventEnvelope, apply: Callable[[Session], Any]) -> None:
        self._guard()
        with self.session_factory.begin() as session:
            if not messaging.claim(session, CONSUMER, env):
                return
            apply(session)

    # -------------------------------------------------------------------------------- handlers
    def on_customer_registered(self, env: EventEnvelope, ctx: MessageContext) -> None:
        event = _parse(CustomerRegistered, env)
        self._project(env, lambda s: projections.apply_customer_registered(s, event))

    def on_account_created(self, env: EventEnvelope, ctx: MessageContext) -> None:
        event = _parse(AccountCreated, env)
        self._project(env, lambda s: projections.apply_account_created(s, event))

    def on_payment_requested(self, env: EventEnvelope, ctx: MessageContext) -> None:
        event = _parse(PaymentRequested, env)
        self._project(env, lambda s: projections.apply_payment_requested(s, event))

    def on_payment_status_changed(self, env: EventEnvelope, ctx: MessageContext) -> None:
        event = _parse(PaymentLifecycleEvent, env)
        self._project(env, lambda s: projections.apply_payment_status_changed(s, event))

    def on_evaluate_payment(self, env: EventEnvelope, ctx: MessageContext) -> None:
        cmd = _parse(EvaluatePaymentCommand, env)
        self._guard()
        try:
            with self.session_factory.begin() as session:
                if not messaging.claim(session, CONSUMER, env):
                    return
                outcome = self.assessments.evaluate(session, cmd, env)
                level, decision = outcome.assessment.risk_level, outcome.assessment.decision
                replayed = outcome.replayed
        except IntegrityError as exc:
            # A concurrent copy of the command won the UNIQUE(payment_id) race; the retry replays its result.
            # Eşzamanlı kopya yarışı kazandı; yeniden deneme saklanan sonucu yayımlar.
            raise RetryableError(f"concurrent assessment for payment {cmd.payment_id}") from exc
        if not replayed:
            FRAUD_ASSESSMENTS.labels(level, decision).inc()
        log.info("fraud_assessment_done", payment_id=str(cmd.payment_id), risk_level=level, decision=decision,
                 replayed=replayed)
