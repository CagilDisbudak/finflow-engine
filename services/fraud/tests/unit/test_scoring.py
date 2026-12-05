"""Score / level / decision mapping incl. thresholds from settings. / Skor-seviye-karar eşlemesi."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finflow_common.events.schemas import FraudDecision, RiskLevel, RuleHit
from fraud_service.domain import scoring as s
from fraud_service.domain.thresholds import FraudThresholds

T = FraudThresholds()


def hits(*scores: int) -> list[RuleHit]:
    return [RuleHit(rule=f"R{i}", score=v, description="d", description_tr="t") for i, v in enumerate(scores)]


@pytest.mark.parametrize("score, level, decision", [
    (0, RiskLevel.LOW, FraudDecision.APPROVE),
    (29, RiskLevel.LOW, FraudDecision.APPROVE),
    (30, RiskLevel.MEDIUM, FraudDecision.APPROVE),
    (69, RiskLevel.MEDIUM, FraudDecision.APPROVE),
    (70, RiskLevel.HIGH, FraudDecision.REVIEW),
    (84, RiskLevel.HIGH, FraudDecision.REVIEW),
    (85, RiskLevel.CRITICAL, FraudDecision.REJECT),
    (100, RiskLevel.CRITICAL, FraudDecision.REJECT),
])
def test_level_and_decision_boundaries(score, level, decision):
    assert s.risk_level_for(score, T) is level
    assert s.decision_for(level) is decision


def test_thresholds_from_settings_change_levels():
    strict = FraudThresholds(medium_threshold=10, high_threshold=20, critical_threshold=40)
    assert s.risk_level_for(25, strict) is RiskLevel.HIGH
    assert s.risk_level_for(25, T) is RiskLevel.LOW
    assert s.combine(hits(30, 15), None, strict).decision is FraudDecision.REJECT


def test_combine_sums_rules_and_anomaly_points():
    result = s.combine(hits(35, 20), 0.5, T)
    assert (result.rule_points, result.anomaly_points, result.score) == (55, 15, 70)
    assert result.risk_level is RiskLevel.HIGH and result.decision is FraudDecision.REVIEW


def test_combine_caps_at_100_and_handles_missing_model():
    assert s.combine(hits(40, 35, 30), 1.0, T).score == 100
    no_model = s.combine(hits(10), None, T)
    assert no_model.anomaly_points == 0 and no_model.score == 10


@pytest.mark.parametrize("norm, points", [(None, 0), (0.0, 0), (0.24, 7), (0.61, 18), (1.0, 30), (1.7, 30),
                                          (-0.3, 0)])
def test_anomaly_points(norm, points):
    assert s.anomaly_points(norm) == points


@pytest.mark.parametrize("level, status", [(RiskLevel.LOW, None), (RiskLevel.MEDIUM, "AUTO_APPROVED"),
                                           (RiskLevel.HIGH, "OPEN"), (RiskLevel.CRITICAL, "AUTO_REJECTED")])
def test_alert_status_mapping(level, status):
    assert s.alert_status_for(level) == status


@pytest.mark.parametrize("raw, expected", [("REJECT", FraudDecision.REJECT), (" review ", FraudDecision.REVIEW),
                                           ("approve", FraudDecision.APPROVE), ("", None), (None, None),
                                           ("1", None), ("BLOCK", None)])
def test_parse_forced_decision(raw, expected):
    assert s.parse_forced_decision(raw) == expected


def test_override_clamps_score_into_level_band():
    low = s.combine(hits(5), None, T)
    rejected = s.apply_override(low, FraudDecision.REJECT, T)
    assert (rejected.score, rejected.risk_level, rejected.decision, rejected.forced) == (
        85, RiskLevel.CRITICAL, FraudDecision.REJECT, True)
    review = s.apply_override(low, FraudDecision.REVIEW, T)
    assert (review.score, review.risk_level) == (70, RiskLevel.HIGH)
    high = s.combine(hits(40, 35, 20), None, T)
    assert s.apply_override(high, FraudDecision.REVIEW, T).score == 84
    approved = s.apply_override(high, FraudDecision.APPROVE, T)
    assert (approved.score, approved.risk_level, approved.decision) == (29, RiskLevel.LOW, FraudDecision.APPROVE)


def test_thresholds_validation():
    with pytest.raises(ValueError):
        FraudThresholds(medium_threshold=60, high_threshold=60)
    with pytest.raises(ValueError):
        FraudThresholds(critical_threshold=101)
    with pytest.raises(TypeError):
        FraudThresholds(large_amount=5000.0)  # type: ignore[arg-type]  # floats are never money
    with pytest.raises(ValueError):
        FraudThresholds(large_amount=Decimal("0"))


@given(st.lists(st.integers(min_value=0, max_value=40), max_size=8),
       st.one_of(st.none(), st.floats(min_value=0, max_value=1, allow_nan=False)))
def test_score_always_in_range_and_level_consistent(rule_scores, norm):
    result = s.combine(hits(*rule_scores), norm, T)
    assert 0 <= result.score <= 100
    assert result.risk_level is s.risk_level_for(result.score, T)
    assert result.decision is s.DECISION_BY_LEVEL[result.risk_level]


@given(st.integers(min_value=0, max_value=100), st.sampled_from(list(FraudDecision)))
def test_override_keeps_score_level_decision_consistent(score, forced):
    base = s.ScoreResult(score=score, risk_level=s.risk_level_for(score, T),
                         decision=s.decision_for(s.risk_level_for(score, T)), rule_points=score, anomaly_points=0)
    result = s.apply_override(base, forced, T)
    assert result.decision is forced
    assert s.risk_level_for(result.score, T) is result.risk_level
