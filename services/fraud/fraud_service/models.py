"""SQLAlchemy ORM models of the fraud database. / Dolandırıcılık veritabanının ORM modelleri.

Behavioural projections (customer/account profiles, payment observations, known beneficiaries) are
built from Kafka events; assessments and alerts are the service's own decisions.
Davranışsal projeksiyonlar Kafka olaylarından oluşturulur; değerlendirmeler ve uyarılar servisin kendi kararlarıdır.

Amounts are ``NUMERIC(20,4)`` / ``Decimal`` – never floats. / Tutarlar ``Decimal``'dir, asla float değildir.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from fraud_service.db import Base

Money = Numeric(20, 4)


class CustomerProfile(Base):
    __tablename__ = "customer_profiles"
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="CUSTOMER")
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AccountProfile(Base):
    __tablename__ = "account_profiles"
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class PaymentObservation(Base):
    __tablename__ = "payment_observations"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payment_observations_amount_positive"),
        Index("ix_payment_observations_customer_time", "customer_id", "requested_at"),
        Index("ix_payment_observations_source_time", "source_account_id", "requested_at"),
    )
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    payment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    initiator_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    destination_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="CREATED")
    final_status: Mapped[str | None] = mapped_column(String(20))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class KnownBeneficiary(Base):
    __tablename__ = "known_beneficiaries"
    __table_args__ = (UniqueConstraint("source_account_id", "destination_account_id", name="uq_known_beneficiary"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    destination_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    first_completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class FraudSettingsRow(Base):
    """Single-row table of editable thresholds. / Düzenlenebilir eşiklerin tek satırlık tablosu."""

    __tablename__ = "fraud_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_fraud_settings_single_row"),
        CheckConstraint(
            "0 < medium_threshold AND medium_threshold < high_threshold AND high_threshold < critical_threshold "
            "AND critical_threshold <= 100",
            name="ck_fraud_settings_threshold_order",
        ),
        CheckConstraint("large_amount > 0", name="ck_fraud_settings_large_amount_positive"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    medium_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    high_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    critical_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    large_amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    large_amount_ratio: Mapped[float] = mapped_column(Float, nullable=False)
    velocity_window_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    velocity_max_count: Mapped[int] = mapped_column(Integer, nullable=False)
    new_account_days: Mapped[int] = mapped_column(Integer, nullable=False)
    zscore_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    min_history: Mapped[int] = mapped_column(Integer, nullable=False)
    failed_attempts_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    unusual_daily_multiplier: Mapped[float] = mapped_column(Float, nullable=False)
    unusual_hour_min_history: Mapped[int] = mapped_column(Integer, nullable=False)
    llm_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class FraudAssessment(Base):
    """Immutable decision record (a DB trigger forbids changing the decision). / Değiştirilemez karar kaydı."""

    __tablename__ = "fraud_assessments"
    __table_args__ = (
        CheckConstraint("score BETWEEN 0 AND 100", name="ck_fraud_assessments_score_range"),
        CheckConstraint("risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="ck_fraud_assessments_level"),
        CheckConstraint("decision IN ('APPROVE','REVIEW','REJECT')", name="ck_fraud_assessments_decision"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    saga_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_event_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    payment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    rule_hits: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    anomaly_score: Mapped[float | None] = mapped_column(Float)
    anomaly_points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    llm_explanation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    forced_by_simulation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class FraudAlert(Base):
    __tablename__ = "fraud_alerts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN','APPROVED','REJECTED','AUTO_APPROVED','AUTO_REJECTED')", name="ck_fraud_alerts_status"
        ),
        CheckConstraint("risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="ck_fraud_alerts_level"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assessment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("fraud_assessments.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    saga_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(10), nullable=False)
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    anomaly_score: Mapped[float | None] = mapped_column(Float)
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)
    rule_hits: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    llm_explanation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    review_notes: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ModelVersion(Base):
    """Registry of anomaly-model versions used by assessments. / Kullanılan model sürümlerinin kaydı."""

    __tablename__ = "model_versions"
    version: Mapped[str] = mapped_column(String(40), primary_key=True)
    trained_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
