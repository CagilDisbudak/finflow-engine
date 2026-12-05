"""Fraud assessment of a payment (saga step ``FRAUD_CHECK``). / Bir ödemenin dolandırıcılık değerlendirmesi.

Idempotent per ``payment_id``: a re-sent command (new event id, same payload) re-emits the stored outcome
as a new ``fraud.checked`` event instead of re-evaluating. / ``payment_id`` bazında idempotenttir; yeniden
gönderilen komut saklanan sonucu yeni bir ``fraud.checked`` olayı olarak tekrar yayımlar.

The decision is made only by rules + the anomaly model (+ the failure-simulation override in demos);
LLM explanations never take part. / Kararı yalnızca kurallar ve model verir; LLM asla karara katılmaz.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy.orm import Session

from finflow_common.chaos import Chaos
from finflow_common.events import EventEnvelope, new_event
from finflow_common.events.schemas import EvaluatePaymentCommand, FraudChecked, RuleHit
from finflow_common.logging import get_logger
from fraud_service import SERVICE_NAME
from fraud_service import repositories as repo
from fraud_service.db import messaging
from fraud_service.domain.explanation import build_explanation
from fraud_service.domain.features import build_features
from fraud_service.domain.inputs import PaymentFacts
from fraud_service.domain.rules import evaluate_rules, simulation_override_hit
from fraud_service.domain.scoring import alert_status_for, apply_override, combine, parse_forced_decision
from fraud_service.ml.model import RULES_ONLY_VERSION, AnomalyModel
from fraud_service.models import FraudAlert, FraudAssessment

log = get_logger(__name__)

ModelProvider = Callable[[], AnomalyModel | None]


@dataclass(frozen=True)
class EvaluationOutcome:
    assessment: FraudAssessment
    alert: FraudAlert | None
    replayed: bool


class AssessmentService:
    def __init__(self, model_provider: ModelProvider, chaos: Chaos | None = None) -> None:
        self.model_provider = model_provider
        self.chaos = chaos
        self._registered_versions: set[str] = set()

    # ---------------------------------------------------------------------------------- public
    def evaluate(self, session: Session, cmd: EvaluatePaymentCommand, env: EventEnvelope) -> EvaluationOutcome:
        """Evaluate (or replay) and stage ``fraud.checked`` in the outbox. Caller owns the transaction."""
        existing = repo.get_assessment_by_payment(session, cmd.payment_id)
        if existing is not None:
            alert = repo.get_alert_by_assessment(session, existing.id)
            log.info("fraud_assessment_replayed", payment_id=str(cmd.payment_id), assessment_id=str(existing.id))
            self._emit_checked(session, existing, alert, cmd, env)
            return EvaluationOutcome(existing, alert, replayed=True)

        thresholds = repo.thresholds_from_row(repo.get_settings_row(session))
        # Naive timestamps are interpreted as UTC (windows compare aware datetimes). / Saat dilimsiz → UTC.
        requested_at = cmd.requested_at if cmd.requested_at.tzinfo else cmd.requested_at.replace(tzinfo=UTC)
        repo.ensure_observation(
            session, payment_id=cmd.payment_id, payment_type=str(cmd.payment_type), initiator_id=cmd.initiator_id,
            source_account_id=cmd.source_account_id, destination_account_id=cmd.destination_account_id,
            amount=cmd.amount, currency=cmd.currency, requested_at=requested_at,
        )
        customer_id = repo.resolve_customer(
            session, payment_type=str(cmd.payment_type), initiator_id=cmd.initiator_id,
            source_account_id=cmd.source_account_id, destination_account_id=cmd.destination_account_id,
        )
        payment = PaymentFacts(
            payment_id=cmd.payment_id, payment_type=str(cmd.payment_type), amount=cmd.amount, currency=cmd.currency,
            requested_at=requested_at, customer_id=customer_id, source_account_id=cmd.source_account_id,
            destination_account_id=cmd.destination_account_id,
        )
        behaviour = repo.build_behaviour(session, payment, thresholds)
        hits: list[RuleHit] = evaluate_rules(payment, behaviour, thresholds)
        features = build_features(payment, behaviour)

        model = self.model_provider()
        anomaly = model.score(features) if model is not None else None
        result = combine(hits, anomaly, thresholds)

        forced = parse_forced_decision(self.chaos.value("force_fraud_decision")) if self.chaos else None
        if forced is not None:
            original = {"original_decision": str(result.decision), "original_risk_level": str(result.risk_level),
                        "original_score": result.score}
            result = apply_override(result, forced, thresholds)
            hits.append(simulation_override_hit(str(forced), original))
            log.warning("fraud_decision_forced_by_simulation", payment_id=str(cmd.payment_id), decision=str(forced))

        version = model.version if model is not None else RULES_ONLY_VERSION
        hit_dicts = [h.model_dump(mode="json") for h in hits]
        explanation = build_explanation(
            rule_hits=hit_dicts, score=result.score, risk_level=str(result.risk_level), decision=str(result.decision),
            anomaly_score=anomaly, anomaly_points=result.anomaly_points, model_version=version,
        )
        assessment = FraudAssessment(
            id=uuid.uuid4(), payment_id=cmd.payment_id, saga_id=cmd.saga_id, correlation_id=env.correlation_id[:64],
            source_event_id=env.event_id, customer_id=customer_id, payment_type=str(cmd.payment_type),
            amount=cmd.amount, currency=cmd.currency, score=result.score, risk_level=str(result.risk_level),
            decision=str(result.decision), rule_hits=hit_dicts, features={k: round(v, 6) for k, v in features.items()},
            anomaly_score=anomaly, anomaly_points=result.anomaly_points, model_version=version,
            explanation=explanation, forced_by_simulation=result.forced,
        )
        session.add(assessment)
        session.flush()  # UNIQUE(payment_id) guards concurrent duplicates / eşzamanlı kopyalara karşı koruma

        alert: FraudAlert | None = None
        status = alert_status_for(result.risk_level)
        if status is not None:
            alert = FraudAlert(
                id=uuid.uuid4(), assessment_id=assessment.id, payment_id=cmd.payment_id, saga_id=cmd.saga_id,
                correlation_id=env.correlation_id[:64], customer_id=customer_id, amount=cmd.amount,
                currency=cmd.currency,
                risk_level=str(result.risk_level), risk_score=result.score, decision=str(result.decision),
                status=status, anomaly_score=anomaly, model_version=version, rule_hits=hit_dicts,
                explanation=explanation,
            )
            session.add(alert)
            session.flush()

        if model is not None and model.version not in self._registered_versions:
            repo.register_model_version(session, model.version, model.trained_at, model.metadata)
            self._registered_versions.add(model.version)

        self._emit_checked(session, assessment, alert, cmd, env)
        return EvaluationOutcome(assessment, alert, replayed=False)

    # --------------------------------------------------------------------------------- helpers
    @staticmethod
    def _emit_checked(session: Session, assessment: FraudAssessment, alert: FraudAlert | None,
                      cmd: EvaluatePaymentCommand, env: EventEnvelope) -> None:
        payload = FraudChecked(
            saga_id=cmd.saga_id, payment_id=cmd.payment_id, step=cmd.step, assessment_id=assessment.id,
            risk_score=assessment.score, risk_level=assessment.risk_level, decision=assessment.decision,
            anomaly_score=assessment.anomaly_score, model_version=assessment.model_version,
            rule_hits=[RuleHit.model_validate(h) for h in assessment.rule_hits],
            alert_id=alert.id if alert is not None else None,
        )
        messaging.add(session, new_event("fraud.checked", payload, producer=SERVICE_NAME, key=str(cmd.payment_id),
                                         correlation_id=env.correlation_id, causation_id=env.event_id))
