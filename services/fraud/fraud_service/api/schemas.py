"""Pydantic request/response schemas (docs/api.md §6). Amounts are strings. / API şemaları; tutarlar metin.

Every response that carries model output includes ``model.educational = true``.
Model çıktısı içeren her yanıtta ``model.educational = true`` bulunur.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from finflow_common.events.schemas import ReviewDecision
from finflow_common.money import MoneyAmount, PositiveAmount
from fraud_service import EDUCATIONAL_DISCLAIMER, EDUCATIONAL_DISCLAIMER_TR
from fraud_service.ml.model import AnomalyModel
from fraud_service.models import FraudAlert, FraudAssessment, FraudSettingsRow


class ModelInfo(BaseModel):
    version: str
    trained_at: str | None = None
    educational: bool = True
    disclaimer: str = EDUCATIONAL_DISCLAIMER
    disclaimer_tr: str = EDUCATIONAL_DISCLAIMER_TR
    evaluation: dict[str, Any] | None = None


def model_info(version: str, model: AnomalyModel | None, *, with_metrics: bool = False) -> ModelInfo:
    same = model is not None and model.version == version
    return ModelInfo(
        version=version,
        trained_at=model.trained_at if same and model is not None else None,
        evaluation=model.metadata.get("evaluation") if (with_metrics and same and model is not None) else None,
    )


class RuleHitOut(BaseModel):
    rule: str
    score: int
    description: str
    description_tr: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class AlertOut(BaseModel):
    id: uuid.UUID
    assessment_id: uuid.UUID
    payment_id: uuid.UUID
    saga_id: uuid.UUID
    risk_level: str
    risk_score: int
    decision: str
    status: str
    customer_id: uuid.UUID | None
    amount: MoneyAmount
    currency: str
    anomaly_score: float | None
    model_version: str
    rule_hits: list[RuleHitOut]
    explanation: dict[str, Any]
    llm_explanation: dict[str, Any] | None
    reviewer_id: uuid.UUID | None
    review_notes: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    model: ModelInfo

    @classmethod
    def build(cls, alert: FraudAlert, model: AnomalyModel | None) -> AlertOut:
        return cls(
            id=alert.id, assessment_id=alert.assessment_id, payment_id=alert.payment_id, saga_id=alert.saga_id,
            risk_level=alert.risk_level, risk_score=alert.risk_score, decision=alert.decision, status=alert.status,
            customer_id=alert.customer_id, amount=alert.amount, currency=alert.currency,
            anomaly_score=alert.anomaly_score, model_version=alert.model_version,
            rule_hits=[RuleHitOut.model_validate(h) for h in alert.rule_hits], explanation=alert.explanation,
            llm_explanation=alert.llm_explanation, reviewer_id=alert.reviewer_id, review_notes=alert.review_notes,
            reviewed_at=alert.reviewed_at, created_at=alert.created_at, updated_at=alert.updated_at,
            model=model_info(alert.model_version, model),
        )


class AssessmentOut(BaseModel):
    id: uuid.UUID
    payment_id: uuid.UUID
    saga_id: uuid.UUID
    customer_id: uuid.UUID | None
    payment_type: str
    amount: MoneyAmount
    currency: str
    risk_score: int
    risk_level: str
    decision: str
    rule_hits: list[RuleHitOut]
    features: dict[str, float]
    anomaly_score: float | None
    anomaly_points: int
    model_version: str
    explanation: dict[str, Any]
    llm_explanation: dict[str, Any] | None
    forced_by_simulation: bool
    alert_id: uuid.UUID | None
    alert_status: str | None
    created_at: datetime
    model: ModelInfo

    @classmethod
    def build(cls, a: FraudAssessment, alert: FraudAlert | None, model: AnomalyModel | None) -> AssessmentOut:
        return cls(
            id=a.id, payment_id=a.payment_id, saga_id=a.saga_id, customer_id=a.customer_id,
            payment_type=a.payment_type, amount=a.amount, currency=a.currency, risk_score=a.score,
            risk_level=a.risk_level, decision=a.decision, rule_hits=[RuleHitOut.model_validate(h) for h in a.rule_hits],
            features=a.features, anomaly_score=a.anomaly_score, anomaly_points=a.anomaly_points,
            model_version=a.model_version, explanation=a.explanation, llm_explanation=a.llm_explanation,
            forced_by_simulation=a.forced_by_simulation, alert_id=alert.id if alert else None,
            alert_status=alert.status if alert else None, created_at=a.created_at,
            model=model_info(a.model_version, model),
        )


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: ReviewDecision
    notes: str | None = Field(default=None, max_length=2000)


class SettingsOut(BaseModel):
    medium_threshold: int
    high_threshold: int
    critical_threshold: int
    large_amount: MoneyAmount
    large_amount_ratio: float
    velocity_window_minutes: int
    velocity_max_count: int
    new_account_days: int
    zscore_threshold: float
    min_history: int
    failed_attempts_threshold: int
    unusual_daily_multiplier: float
    unusual_hour_min_history: int
    llm_enabled: bool
    llm_provider: str
    updated_at: datetime
    updated_by: uuid.UUID | None

    @classmethod
    def build(cls, row: FraudSettingsRow, llm_provider: str) -> SettingsOut:
        fields = {name: getattr(row, name) for name in cls.model_fields if name != "llm_provider"}
        return cls(**fields, llm_provider=llm_provider)


class SettingsUpdate(BaseModel):
    """Partial update; unspecified fields keep their value. / Kısmi güncelleme."""

    model_config = ConfigDict(extra="forbid")
    medium_threshold: int | None = Field(default=None, ge=1, le=100)
    high_threshold: int | None = Field(default=None, ge=1, le=100)
    critical_threshold: int | None = Field(default=None, ge=1, le=100)
    large_amount: PositiveAmount | None = None
    large_amount_ratio: float | None = Field(default=None, ge=1.0, le=1000.0)
    velocity_window_minutes: int | None = Field(default=None, ge=1, le=1440)
    velocity_max_count: int | None = Field(default=None, ge=1, le=1000)
    new_account_days: int | None = Field(default=None, ge=0, le=3650)
    zscore_threshold: float | None = Field(default=None, ge=0.5, le=50.0)
    min_history: int | None = Field(default=None, ge=1, le=1000)
    failed_attempts_threshold: int | None = Field(default=None, ge=1, le=100)
    unusual_daily_multiplier: float | None = Field(default=None, ge=1.0, le=100.0)
    unusual_hour_min_history: int | None = Field(default=None, ge=1, le=10000)
    llm_enabled: bool | None = None


class StatsOut(BaseModel):
    risk_distribution: dict[str, int]
    decisions: dict[str, int]
    alerts_by_status: dict[str, int]
    open_alerts: int
    total_assessments: int
    forced_by_simulation: int
    model: ModelInfo
