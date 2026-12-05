"""Data access for the fraud database (repository pattern). / Dolandırıcılık veritabanı veri erişimi.

Projection writes are idempotent upserts so that re-delivered or out-of-order events converge.
Projeksiyon yazımları idempotent upsert'lerdir; tekrar veya sırasız gelen olaylar aynı sonuca ulaşır.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fraud_service.domain.inputs import BehaviourSnapshot, PaymentFacts
from fraud_service.domain.thresholds import FraudThresholds
from fraud_service.models import (
    AccountProfile,
    CustomerProfile,
    FraudAlert,
    FraudAssessment,
    FraudSettingsRow,
    KnownBeneficiary,
    ModelVersion,
    PaymentObservation,
)

HISTORY_DAYS = 90
DAILY_BASELINE_DAYS = 30
HISTORY_LIMIT = 2000
EXCLUDED_FROM_AMOUNT_HISTORY = frozenset({"FAILED", "CANCELLED"})
TERMINAL_STATUSES = frozenset({"COMPLETED", "FAILED", "CANCELLED", "REVERSED"})

THRESHOLD_FIELDS = tuple(FraudThresholds.__dataclass_fields__)


def _days_between(later: datetime, earlier: datetime) -> float:
    return max((later - earlier).total_seconds() / 86400.0, 0.0)


# ------------------------------------------------------------------------------------- settings
def get_settings_row(session: Session, *, for_update: bool = False) -> FraudSettingsRow:
    stmt = select(FraudSettingsRow).where(FraudSettingsRow.id == 1)
    if for_update:
        stmt = stmt.with_for_update()
    row = session.execute(stmt).scalar_one_or_none()
    if row is None:  # the migration seeds it; recreate defaults defensively / varsayılanlar
        defaults = FraudThresholds()
        session.execute(insert(FraudSettingsRow).values(id=1, **defaults.as_dict()).on_conflict_do_nothing())
        row = session.execute(stmt).scalar_one()
    return row


def thresholds_from_row(row: FraudSettingsRow) -> FraudThresholds:
    values = {name: getattr(row, name) for name in THRESHOLD_FIELDS}
    values["large_amount"] = Decimal(row.large_amount)
    return FraudThresholds(**values)


# ---------------------------------------------------------------------------------- projections
def upsert_customer(session: Session, customer_id: uuid.UUID, role: str, registered_at: datetime) -> None:
    stmt = insert(CustomerProfile).values(customer_id=customer_id, role=role, registered_at=registered_at)
    session.execute(stmt.on_conflict_do_update(
        index_elements=[CustomerProfile.customer_id],
        set_={"role": stmt.excluded.role, "registered_at": stmt.excluded.registered_at, "updated_at": func.now()},
    ))


def upsert_account(session: Session, *, account_id: uuid.UUID, customer_id: uuid.UUID, account_type: str,
                   currency: str, opened_at: datetime) -> None:
    stmt = insert(AccountProfile).values(account_id=account_id, customer_id=customer_id, account_type=account_type,
                                         currency=currency, opened_at=opened_at)
    session.execute(stmt.on_conflict_do_update(
        index_elements=[AccountProfile.account_id],
        set_={"customer_id": stmt.excluded.customer_id, "account_type": stmt.excluded.account_type,
              "currency": stmt.excluded.currency, "opened_at": stmt.excluded.opened_at, "updated_at": func.now()},
    ))


def get_account(session: Session, account_id: uuid.UUID | None) -> AccountProfile | None:
    if account_id is None:
        return None
    return session.get(AccountProfile, account_id)


def get_customer(session: Session, customer_id: uuid.UUID | None) -> CustomerProfile | None:
    if customer_id is None:
        return None
    return session.get(CustomerProfile, customer_id)


def resolve_customer(session: Session, *, payment_type: str, initiator_id: uuid.UUID,
                     source_account_id: uuid.UUID | None, destination_account_id: uuid.UUID | None) -> uuid.UUID:
    """Owner of the source account, else of the destination (deposits), else the initiator.

    Müşteri: kaynak hesabın sahibi, yoksa hedef hesabın (yatırma), yoksa işlemi başlatan.
    """
    source = get_account(session, source_account_id)
    if source is not None:
        return source.customer_id
    if payment_type == "DEPOSIT":
        destination = get_account(session, destination_account_id)
        if destination is not None:
            return destination.customer_id
    return initiator_id


def ensure_observation(session: Session, *, payment_id: uuid.UUID, payment_type: str, initiator_id: uuid.UUID,
                       source_account_id: uuid.UUID | None, destination_account_id: uuid.UUID | None,
                       amount: Decimal, currency: str, requested_at: datetime, status: str = "CREATED") -> None:
    """Insert the observation if unseen (first writer wins). / Gözlem yoksa ekler."""
    customer_id = resolve_customer(session, payment_type=payment_type, initiator_id=initiator_id,
                                   source_account_id=source_account_id, destination_account_id=destination_account_id)
    session.execute(insert(PaymentObservation).values(
        payment_id=payment_id, payment_type=payment_type, customer_id=customer_id, initiator_id=initiator_id,
        source_account_id=source_account_id, destination_account_id=destination_account_id, amount=amount,
        currency=currency, requested_at=requested_at, status=status,
    ).on_conflict_do_nothing(index_elements=[PaymentObservation.payment_id]))


def apply_status(session: Session, payment_id: uuid.UUID, to_status: str, changed_at: datetime) -> PaymentObservation:
    """Apply a status change; on first COMPLETED register the known beneficiary. / Durum değişikliğini uygular."""
    obs = session.execute(
        select(PaymentObservation).where(PaymentObservation.payment_id == payment_id).with_for_update()
    ).scalar_one()
    first_completion = to_status == "COMPLETED" and obs.completed_at is None
    obs.status = to_status
    obs.updated_at = func.now()
    if to_status in TERMINAL_STATUSES:
        obs.final_status = to_status
    if to_status == "COMPLETED" and obs.completed_at is None:
        obs.completed_at = changed_at
    if to_status == "FAILED" and obs.failed_at is None:
        obs.failed_at = changed_at
    if first_completion and obs.source_account_id and obs.destination_account_id:
        upsert_known_beneficiary(session, obs.source_account_id, obs.destination_account_id, changed_at)
    return obs


def upsert_known_beneficiary(session: Session, source: uuid.UUID, destination: uuid.UUID, at: datetime) -> None:
    stmt = insert(KnownBeneficiary).values(source_account_id=source, destination_account_id=destination,
                                           first_completed_at=at, last_completed_at=at, completed_count=1)
    session.execute(stmt.on_conflict_do_update(
        constraint="uq_known_beneficiary",
        set_={"last_completed_at": func.greatest(KnownBeneficiary.last_completed_at, stmt.excluded.last_completed_at),
              "first_completed_at": func.least(KnownBeneficiary.first_completed_at,
                                               stmt.excluded.first_completed_at),
              "completed_count": KnownBeneficiary.completed_count + 1},
    ))


def is_known_beneficiary(session: Session, source: uuid.UUID | None, destination: uuid.UUID | None) -> bool:
    if source is None or destination is None:
        return False
    stmt = select(KnownBeneficiary.id).where(KnownBeneficiary.source_account_id == source,
                                             KnownBeneficiary.destination_account_id == destination)
    return session.execute(stmt).first() is not None


# ---------------------------------------------------------------------------------- behaviour
@dataclass(frozen=True)
class _PriorPayment:
    amount: Decimal
    currency: str
    requested_at: datetime
    status: str
    final_status: str | None


def _prior_payments(session: Session, payment: PaymentFacts) -> list[_PriorPayment]:
    if payment.customer_id is None:
        return []
    ref = payment.requested_at
    rows = session.execute(
        select(PaymentObservation.amount, PaymentObservation.currency, PaymentObservation.requested_at,
               PaymentObservation.status, PaymentObservation.final_status)
        .where(PaymentObservation.customer_id == payment.customer_id,
               PaymentObservation.payment_id != payment.payment_id,
               PaymentObservation.requested_at <= ref,
               PaymentObservation.requested_at > ref - timedelta(days=HISTORY_DAYS))
        .order_by(PaymentObservation.requested_at.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    return [_PriorPayment(Decimal(r.amount), r.currency, r.requested_at, r.status, r.final_status) for r in rows]


def _avg_daily_count(prior: Sequence[_PriorPayment], today: date, ref: datetime) -> float | None:
    since = ref - timedelta(days=DAILY_BASELINE_DAYS)
    per_day: dict[date, int] = {}
    for p in prior:
        day = p.requested_at.date()
        if p.requested_at > since and day != today:
            per_day[day] = per_day.get(day, 0) + 1
    if len(per_day) < 3:  # too little history for a baseline / temel için yetersiz geçmiş
        return None
    return sum(per_day.values()) / len(per_day)


def build_behaviour(session: Session, payment: PaymentFacts, thresholds: FraudThresholds) -> BehaviourSnapshot:
    """Assemble the behavioural snapshot used by rules and features. / Davranış özetini oluşturur."""
    ref = payment.requested_at
    prior = _prior_payments(session, payment)
    in_window = ref - timedelta(minutes=thresholds.velocity_window_minutes)
    today = ref.date()

    def final(p: _PriorPayment) -> str:
        return p.final_status or p.status

    source = get_account(session, payment.source_account_id)
    customer = get_customer(session, payment.customer_id)
    destination = get_account(session, payment.destination_account_id)
    return BehaviourSnapshot(
        history_amounts=tuple(p.amount for p in prior
                              if p.currency == payment.currency and final(p) not in EXCLUDED_FROM_AMOUNT_HISTORY),
        history_hours=tuple(p.requested_at.hour for p in prior),
        tx_count_1h=sum(1 for p in prior if p.requested_at > ref - timedelta(hours=1)),
        tx_count_24h=sum(1 for p in prior if p.requested_at > ref - timedelta(hours=24)),
        tx_count_window=sum(1 for p in prior if p.requested_at > in_window),
        today_count=sum(1 for p in prior if p.requested_at.date() == today),
        avg_daily_count=_avg_daily_count(prior, today, ref),
        failed_24h=sum(1 for p in prior if final(p) == "FAILED" and p.requested_at > ref - timedelta(hours=24)),
        account_age_days=_days_between(ref, source.opened_at) if source else None,
        customer_age_days=_days_between(ref, customer.registered_at) if customer else None,
        destination_age_days=_days_between(ref, destination.opened_at) if destination else None,
        destination_owner_id=destination.customer_id if destination else None,
        is_known_beneficiary=is_known_beneficiary(session, payment.source_account_id, payment.destination_account_id),
    )


# --------------------------------------------------------------------------- assessments/alerts
def get_assessment_by_payment(session: Session, payment_id: uuid.UUID) -> FraudAssessment | None:
    return session.execute(select(FraudAssessment).where(FraudAssessment.payment_id == payment_id)).scalar_one_or_none()


def get_alert_by_assessment(session: Session, assessment_id: uuid.UUID) -> FraudAlert | None:
    return session.execute(select(FraudAlert).where(FraudAlert.assessment_id == assessment_id)).scalar_one_or_none()


def get_alert(session: Session, alert_id: uuid.UUID, *, for_update: bool = False) -> FraudAlert | None:
    stmt = select(FraudAlert).where(FraudAlert.id == alert_id)
    if for_update:
        stmt = stmt.with_for_update()
    return session.execute(stmt).scalar_one_or_none()


def get_assessment(session: Session, assessment_id: uuid.UUID) -> FraudAssessment | None:
    return session.get(FraudAssessment, assessment_id)


def list_alerts(session: Session, *, status: str | None = None, risk_level: str | None = None,
                date_from: datetime | None = None, date_to: datetime | None = None, search: str | None = None,
                offset: int = 0, limit: int = 20) -> tuple[list[FraudAlert], int]:
    conditions: list[Any] = []
    if status:
        conditions.append(FraudAlert.status == status)
    if risk_level:
        conditions.append(FraudAlert.risk_level == risk_level)
    if date_from:
        conditions.append(FraudAlert.created_at >= date_from)
    if date_to:
        conditions.append(FraudAlert.created_at <= date_to)
    if search:
        term = search.strip()
        try:
            as_uuid = uuid.UUID(term)
        except ValueError:
            conditions.append(cast(FraudAlert.rule_hits, Text).ilike(f"%{term}%"))
        else:
            conditions.append(or_(FraudAlert.id == as_uuid, FraudAlert.payment_id == as_uuid,
                                  FraudAlert.customer_id == as_uuid))
    total = session.execute(select(func.count()).select_from(FraudAlert).where(*conditions)).scalar_one()
    rows = session.execute(
        select(FraudAlert).where(*conditions).order_by(FraudAlert.created_at.desc(), FraudAlert.id)
        .offset(offset).limit(limit)
    ).scalars().all()
    return list(rows), int(total)


def count_by(session: Session, column: Any) -> dict[str, int]:
    rows = session.execute(select(column, func.count()).group_by(column)).all()
    return {str(key): int(n) for key, n in rows}


def register_model_version(session: Session, version: str, trained_at: str | None, metadata: dict[str, Any]) -> None:
    parsed = datetime.fromisoformat(trained_at) if trained_at else None
    session.execute(insert(ModelVersion).values(version=version, trained_at=parsed, model_metadata=metadata)
                    .on_conflict_do_nothing(index_elements=[ModelVersion.version]))
