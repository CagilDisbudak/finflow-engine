"""Risk scoring: rule points + anomaly points → score → risk level → decision.

Risk puanlama: kural puanları + anomali puanı → skor → risk seviyesi → karar.

* ``score = min(100, Σ rule scores + round(anomaly_norm · 30))``
* LOW ``< medium`` ≤ MEDIUM ``< high`` ≤ HIGH ``< critical`` ≤ CRITICAL (thresholds from settings)
* LOW/MEDIUM → APPROVE, HIGH → REVIEW (saga waits for an analyst), CRITICAL → REJECT
* Alerts: MEDIUM → AUTO_APPROVED (informational), HIGH → OPEN, CRITICAL → AUTO_REJECTED; LOW → no alert.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from finflow_common.events.schemas import FraudDecision, RiskLevel, RuleHit
from fraud_service.domain.thresholds import FraudThresholds

ANOMALY_WEIGHT = 30
MAX_SCORE = 100

DECISION_BY_LEVEL: dict[RiskLevel, FraudDecision] = {
    RiskLevel.LOW: FraudDecision.APPROVE,
    RiskLevel.MEDIUM: FraudDecision.APPROVE,
    RiskLevel.HIGH: FraudDecision.REVIEW,
    RiskLevel.CRITICAL: FraudDecision.REJECT,
}

ALERT_STATUS_BY_LEVEL: dict[RiskLevel, str | None] = {
    RiskLevel.LOW: None,
    RiskLevel.MEDIUM: "AUTO_APPROVED",
    RiskLevel.HIGH: "OPEN",
    RiskLevel.CRITICAL: "AUTO_REJECTED",
}

#: Risk level implied by a forced (simulated) decision. / Zorlanan karara karşılık gelen risk seviyesi.
LEVEL_FOR_FORCED_DECISION: dict[FraudDecision, RiskLevel] = {
    FraudDecision.APPROVE: RiskLevel.LOW,
    FraudDecision.REVIEW: RiskLevel.HIGH,
    FraudDecision.REJECT: RiskLevel.CRITICAL,
}


@dataclass(frozen=True)
class ScoreResult:
    score: int
    risk_level: RiskLevel
    decision: FraudDecision
    rule_points: int
    anomaly_points: int
    forced: bool = False


def anomaly_points(anomaly_norm: float | None) -> int:
    """``round(anomaly_norm · 30)``; no model → 0 points. / Model yoksa 0 puan."""
    if anomaly_norm is None:
        return 0
    clipped = min(max(float(anomaly_norm), 0.0), 1.0)
    return round(clipped * ANOMALY_WEIGHT)


def risk_level_for(score: int, t: FraudThresholds) -> RiskLevel:
    if score >= t.critical_threshold:
        return RiskLevel.CRITICAL
    if score >= t.high_threshold:
        return RiskLevel.HIGH
    if score >= t.medium_threshold:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def decision_for(level: RiskLevel) -> FraudDecision:
    return DECISION_BY_LEVEL[level]


def alert_status_for(level: RiskLevel) -> str | None:
    return ALERT_STATUS_BY_LEVEL[level]


def combine(hits: Iterable[RuleHit], anomaly_norm: float | None, t: FraudThresholds) -> ScoreResult:
    """Combine rule hits and the anomaly score. / Kural eşleşmelerini ve anomali skorunu birleştirir."""
    rule_points = sum(max(h.score, 0) for h in hits)
    points = anomaly_points(anomaly_norm)
    score = min(MAX_SCORE, rule_points + points)
    level = risk_level_for(score, t)
    return ScoreResult(score=score, risk_level=level, decision=decision_for(level), rule_points=rule_points,
                       anomaly_points=points)


def parse_forced_decision(value: str | None) -> FraudDecision | None:
    """Parse the chaos flag value (``APPROVE``/``REVIEW``/``REJECT``); anything else is ignored."""
    if not value:
        return None
    try:
        return FraudDecision(value.strip().upper())
    except ValueError:
        return None


def apply_override(result: ScoreResult, forced: FraudDecision, t: FraudThresholds) -> ScoreResult:
    """Force a decision (failure simulation); level follows the decision and the score is clamped into
    that level's band so score, level and decision stay consistent.

    Kararı zorlar (hata simülasyonu); seviye karara uyar ve skor o seviyenin aralığına sıkıştırılır.
    """
    level = LEVEL_FOR_FORCED_DECISION[forced]
    if level is RiskLevel.LOW:
        score = min(result.score, t.medium_threshold - 1)
    elif level is RiskLevel.HIGH:
        score = min(max(result.score, t.high_threshold), t.critical_threshold - 1)
    else:
        score = max(result.score, t.critical_threshold)
    return replace(result, score=score, risk_level=level, decision=forced, forced=True)
