"""Each rule: positive and negative cases. / Her kural için pozitif ve negatif durumlar."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from fraud_service.domain import rules as r
from fraud_service.domain.inputs import BehaviourSnapshot, PaymentFacts
from fraud_service.domain.thresholds import FraudThresholds

T = FraudThresholds()
CUSTOMER = uuid.uuid4()
SRC, DST = uuid.uuid4(), uuid.uuid4()
AT = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)


def pay(amount: str = "100.00", *, payment_type: str = "TRANSFER", at: datetime = AT,
        source: uuid.UUID | None = SRC, destination: uuid.UUID | None = DST) -> PaymentFacts:
    return PaymentFacts(payment_id=uuid.uuid4(), payment_type=payment_type, amount=Decimal(amount), currency="USD",
                        requested_at=at, customer_id=CUSTOMER, source_account_id=source,
                        destination_account_id=destination)


def hist(*amounts: str) -> tuple[Decimal, ...]:
    return tuple(Decimal(a) for a in amounts)


KNOWN = BehaviourSnapshot(is_known_beneficiary=True)


# ------------------------------------------------------------------------------- LARGE_AMOUNT
def test_large_amount_absolute_threshold():
    hit = r.rule_large_amount(pay("5000.00"), KNOWN, T)
    assert hit is not None and hit.rule == r.LARGE_AMOUNT and hit.score == 30
    assert "5000.00" in hit.description and hit.description_tr and "eşiğine" in hit.description_tr
    assert hit.details["absolute_hit"] is True and hit.details["ratio_hit"] is False


def test_large_amount_below_threshold_without_history_is_no_hit():
    assert r.rule_large_amount(pay("4999.99"), KNOWN, T) is None


def test_large_amount_threshold_is_in_usd_for_every_currency():
    """5,000 TRY (≈ 145 USD) is not large; 200,000 TRY (≈ 5,797 USD) is. / Eşik USD karşılığıyla uygulanır."""
    small = pay("5000.00")
    assert r.rule_large_amount(small.__class__(**{**small.__dict__, "currency": "TRY"}), KNOWN, T) is None
    big = pay("200000.00")
    hit = r.rule_large_amount(big.__class__(**{**big.__dict__, "currency": "TRY"}), KNOWN, T)
    assert hit is not None and hit.details["usd_equivalent"] == "5797.10"
    assert hit.details["threshold"] == "5000.00" and hit.details["threshold_currency"] == "USD"
    assert "≈ 5797.10 USD" in hit.description and "≈ 5797.10 USD" in hit.description_tr


def test_large_amount_ratio_to_customer_average():
    b = BehaviourSnapshot(history_amounts=hist("100", "100", "100", "100", "100"))
    hit = r.rule_large_amount(pay("600.00"), b, T)
    assert hit is not None and hit.score == 25 and hit.details["ratio_to_average"] == 6.0
    assert "6.0x" in hit.description and "6,0 katı" in hit.description_tr


def test_large_amount_ratio_needs_minimum_history():
    b = BehaviourSnapshot(history_amounts=hist("100", "100"))
    assert r.rule_large_amount(pay("600.00"), b, T) is None


def test_large_amount_both_components_score_40():
    b = BehaviourSnapshot(history_amounts=hist("500", "500", "500", "500", "500"))
    hit = r.rule_large_amount(pay("9000.00"), b, T)
    assert hit is not None and hit.score == 40 and ";" in hit.description


def test_large_amount_threshold_from_settings():
    custom = FraudThresholds(large_amount=Decimal("100.00"))
    assert r.rule_large_amount(pay("150.00"), KNOWN, custom) is not None
    assert r.rule_large_amount(pay("150.00"), KNOWN, T) is None


# ----------------------------------------------------------------------------------- VELOCITY
def test_velocity_hit_when_count_exceeds_limit():
    hit = r.rule_velocity(pay(), BehaviourSnapshot(tx_count_window=5), T)  # 6 including this one
    assert hit is not None and hit.score == 25 and hit.details["count"] == 6


def test_velocity_score_grows_and_caps():
    assert r.rule_velocity(pay(), BehaviourSnapshot(tx_count_window=7), T).score == 35
    assert r.rule_velocity(pay(), BehaviourSnapshot(tx_count_window=50), T).score == 35


def test_velocity_no_hit_at_limit():
    assert r.rule_velocity(pay(), BehaviourSnapshot(tx_count_window=4), T) is None


# -------------------------------------------------------------------------------- NEW_ACCOUNT
def test_new_account_source_account_young():
    hit = r.rule_new_account(pay(), BehaviourSnapshot(account_age_days=2.0, customer_age_days=300), T)
    assert hit is not None and hit.score == 15 and "Source account" in hit.description


def test_new_account_both_young_and_less_than_a_day():
    hit = r.rule_new_account(pay(), BehaviourSnapshot(account_age_days=0.5, customer_age_days=0.5), T)
    assert hit is not None and hit.score == 25 and "Müşteri" in hit.description_tr


def test_new_account_no_hit_for_established_or_unknown():
    assert r.rule_new_account(pay(), BehaviourSnapshot(account_age_days=30, customer_age_days=30), T) is None
    assert r.rule_new_account(pay(), BehaviourSnapshot(), T) is None


# -------------------------------------------------------------------- SPENDING_PATTERN_CHANGE
def test_spending_pattern_change_high_zscore():
    b = BehaviourSnapshot(history_amounts=hist("90", "100", "110", "95", "105", "100"))
    hit = r.rule_spending_pattern_change(pay("200.00"), b, T)
    assert hit is not None and hit.score == 25 and hit.details["z_score"] > 6


def test_spending_pattern_change_moderate_zscore_scores_20():
    b = BehaviourSnapshot(history_amounts=hist("90", "100", "110", "95", "105", "100"))
    hit = r.rule_spending_pattern_change(pay("130.00"), b, T)
    assert hit is not None and hit.score == 20


def test_spending_pattern_change_constant_history_uses_fallback_spread():
    b = BehaviourSnapshot(history_amounts=hist("100", "100", "100", "100", "100"))
    assert r.rule_spending_pattern_change(pay("140.00"), b, T) is not None  # (140-100)/10 = 4
    assert r.rule_spending_pattern_change(pay("120.00"), b, T) is None  # z = 2


def test_spending_pattern_change_no_hit_for_normal_amount_or_short_history():
    b = BehaviourSnapshot(history_amounts=hist("90", "100", "110", "95", "105", "100"))
    assert r.rule_spending_pattern_change(pay("108.00"), b, T) is None
    assert r.rule_spending_pattern_change(pay("1000.00"), BehaviourSnapshot(history_amounts=hist("1", "2")), T) is None


# --------------------------------------------------------------------------- REPEATED_FAILURES
def test_repeated_failures_hit_and_cap():
    assert r.rule_repeated_failures(pay(), BehaviourSnapshot(failed_24h=3), T).score == 20
    assert r.rule_repeated_failures(pay(), BehaviourSnapshot(failed_24h=4), T).score == 25
    assert r.rule_repeated_failures(pay(), BehaviourSnapshot(failed_24h=10), T).score == 30


def test_repeated_failures_no_hit_below_threshold():
    assert r.rule_repeated_failures(pay(), BehaviourSnapshot(failed_24h=2), T) is None


# ---------------------------------------------------------------------------- NEW_BENEFICIARY
def test_new_beneficiary_first_transfer():
    hit = r.rule_new_beneficiary(pay(), BehaviourSnapshot(destination_age_days=400), T)
    assert hit is not None and hit.score == 10 and hit.description_tr == "Bu alıcıya ilk transfer"


def test_new_beneficiary_with_new_destination_account_scores_20():
    hit = r.rule_new_beneficiary(pay(), BehaviourSnapshot(destination_age_days=1.0), T)
    assert hit is not None and hit.score == 20 and hit.details["destination_account_new"] is True


@pytest.mark.parametrize("behaviour, payment", [
    (BehaviourSnapshot(is_known_beneficiary=True), pay()),
    (BehaviourSnapshot(destination_owner_id=CUSTOMER), pay()),  # own account / kendi hesabı
    (BehaviourSnapshot(), pay(payment_type="DEPOSIT", source=None)),
    (BehaviourSnapshot(), pay(payment_type="WITHDRAWAL", destination=None)),
    (BehaviourSnapshot(), pay(payment_type="REFUND")),
])
def test_new_beneficiary_negative_cases(behaviour, payment):
    assert r.rule_new_beneficiary(payment, behaviour, T) is None


# -------------------------------------------------------------------------- UNUSUAL_FREQUENCY
def test_unusual_hour_vs_history():
    b = BehaviourSnapshot(history_hours=tuple([13, 14, 15] * 4))
    hit = r.rule_unusual_frequency(pay(at=datetime(2026, 12, 5, 3, 0, tzinfo=UTC)), b, T)
    assert hit is not None and hit.score == 10 and hit.details["unusual_hour"] is True
    assert "03:00 UTC" in hit.description


def test_usual_hour_and_wraparound_is_no_hit():
    b = BehaviourSnapshot(history_hours=tuple([23, 0, 1] * 4))
    assert r.rule_unusual_frequency(pay(at=datetime(2026, 12, 5, 0, 30, tzinfo=UTC)), b, T) is None
    b2 = BehaviourSnapshot(history_hours=tuple([23] * 12))
    assert r.rule_unusual_frequency(pay(at=datetime(2026, 12, 5, 0, 0, tzinfo=UTC)), b2, T) is None


def test_unusual_hour_requires_history():
    b = BehaviourSnapshot(history_hours=(13, 14))
    assert r.rule_unusual_frequency(pay(at=datetime(2026, 12, 5, 3, 0, tzinfo=UTC)), b, T) is None


def test_unusual_daily_count_and_combined_score():
    b = BehaviourSnapshot(today_count=4, avg_daily_count=1.0)
    hit = r.rule_unusual_frequency(pay(), b, T)
    assert hit is not None and hit.score == 15 and hit.details["today_count"] == 5
    both = BehaviourSnapshot(today_count=4, avg_daily_count=1.0, history_hours=tuple([10] * 12))
    hit2 = r.rule_unusual_frequency(pay(at=datetime(2026, 12, 5, 22, 0, tzinfo=UTC)), both, T)
    assert hit2 is not None and hit2.score == 20


def test_daily_count_within_normal_range_is_no_hit():
    assert r.rule_unusual_frequency(pay(), BehaviourSnapshot(today_count=2, avg_daily_count=2.0), T) is None
    assert r.rule_unusual_frequency(pay(), BehaviourSnapshot(today_count=1, avg_daily_count=0.2), T) is None
    assert r.rule_unusual_frequency(pay(), BehaviourSnapshot(today_count=9), T) is None  # no baseline


# ----------------------------------------------------------------------------------- engine
def test_evaluate_rules_returns_hits_in_order_and_empty_for_benign():
    benign = BehaviourSnapshot(is_known_beneficiary=True, account_age_days=500, customer_age_days=500)
    assert r.evaluate_rules(pay("50.00"), benign, T) == []
    risky = BehaviourSnapshot(tx_count_window=6, account_age_days=1, destination_age_days=1)
    names = [h.rule for h in r.evaluate_rules(pay("6000.00"), risky, T)]
    assert names == [r.LARGE_AMOUNT, r.VELOCITY, r.NEW_ACCOUNT, r.NEW_BENEFICIARY]


def test_every_hit_is_bilingual():
    risky = BehaviourSnapshot(history_amounts=hist(*["10"] * 6), history_hours=tuple([10] * 12), tx_count_window=9,
                              account_age_days=0.2, customer_age_days=0.2, failed_24h=5, destination_age_days=0.1,
                              today_count=6, avg_daily_count=1.0)
    hits = r.evaluate_rules(pay("9000.00", at=datetime(2026, 12, 5, 2, 0, tzinfo=UTC)), risky, T)
    assert {h.rule for h in hits} == set(r.ALL_RULES)
    for h in hits:
        assert h.description and h.description_tr and h.description != h.description_tr


def test_simulation_override_hit():
    hit = r.simulation_override_hit("REJECT", {"original_decision": "APPROVE"})
    assert hit.rule == r.SIMULATION_OVERRIDE and hit.score == 0 and hit.details["forced_decision"] == "REJECT"


def test_amount_stats():
    assert r.amount_stats(()) == (0, None, None)
    n, mean, std = r.amount_stats(hist("2", "4", "4", "4", "5", "5", "7", "9"))
    assert n == 8 and mean == Decimal("5") and std == Decimal("2")
