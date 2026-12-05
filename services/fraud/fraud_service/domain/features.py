"""Model feature vector (floats are fine here: these are model inputs, never money).

Model öznitelik vektörü (burada float kullanılabilir: bunlar model girdileridir, para değildir).

The same definitions are used to generate the synthetic training data, so production features and
training features share one contract. / Aynı tanımlar sentetik eğitim verisi için de kullanılır.
"""

from __future__ import annotations

import math
from decimal import Decimal

from fraud_service.domain.inputs import BehaviourSnapshot, PaymentFacts, is_new_beneficiary

FEATURE_NAMES: tuple[str, ...] = (
    "log_amount",
    "amount_to_avg_ratio",
    "hour_sin",
    "hour_cos",
    "tx_count_1h",
    "tx_count_24h",
    "account_age_days",
    "is_new_beneficiary",
    "failed_24h",
)

MAX_RATIO = 1000.0
MAX_AGE_DAYS = 3650.0
UNKNOWN_AGE_DAYS = 365.0  # missing projection → treated as an established account / bilinmeyen yaş


def mean_amount(amounts: tuple[Decimal, ...]) -> Decimal | None:
    if not amounts:
        return None
    return sum(amounts, Decimal("0")) / Decimal(len(amounts))


def hour_angle(hour: float) -> tuple[float, float]:
    """Cyclical encoding of the hour of day. / Günün saatinin döngüsel kodlaması."""
    angle = 2.0 * math.pi * (hour % 24.0) / 24.0
    return math.sin(angle), math.cos(angle)


def build_features(payment: PaymentFacts, behaviour: BehaviourSnapshot) -> dict[str, float]:
    """Compute the 9 model features. / 9 model özniteliğini hesaplar."""
    avg = mean_amount(behaviour.history_amounts)
    ratio = float(payment.amount / avg) if avg is not None and avg > 0 else 1.0
    when = payment.requested_at
    hour = when.hour + when.minute / 60.0
    hour_sin, hour_cos = hour_angle(hour)
    if behaviour.account_age_days is not None:
        age = behaviour.account_age_days
    elif behaviour.customer_age_days is not None:
        age = behaviour.customer_age_days
    else:
        age = UNKNOWN_AGE_DAYS
    return {
        "log_amount": math.log1p(float(payment.amount)),
        "amount_to_avg_ratio": min(max(ratio, 0.0), MAX_RATIO),
        "hour_sin": hour_sin,
        "hour_cos": hour_cos,
        "tx_count_1h": float(behaviour.tx_count_1h),
        "tx_count_24h": float(behaviour.tx_count_24h),
        "account_age_days": min(max(age, 0.0), MAX_AGE_DAYS),
        "is_new_beneficiary": 1.0 if is_new_beneficiary(payment, behaviour) else 0.0,
        "failed_24h": float(behaviour.failed_24h),
    }


def as_vector(features: dict[str, float]) -> list[float]:
    return [float(features[name]) for name in FEATURE_NAMES]
