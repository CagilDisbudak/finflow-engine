"""Feature vector and deterministic explanations. / Öznitelik vektörü ve deterministik açıklamalar."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from fraud_service.domain.explanation import build_explanation, template_narrative
from fraud_service.domain.features import FEATURE_NAMES, UNKNOWN_AGE_DAYS, as_vector, build_features
from fraud_service.domain.inputs import BehaviourSnapshot, PaymentFacts
from fraud_service.domain.rules import simulation_override_hit

CUSTOMER = uuid.uuid4()


def pay(amount: str = "100.00", hour: int = 6, payment_type: str = "TRANSFER") -> PaymentFacts:
    return PaymentFacts(payment_id=uuid.uuid4(), payment_type=payment_type, amount=Decimal(amount), currency="USD",
                        requested_at=datetime(2026, 12, 5, hour, 0, tzinfo=UTC), customer_id=CUSTOMER,
                        source_account_id=uuid.uuid4(), destination_account_id=uuid.uuid4())


def test_feature_names_contract():
    assert FEATURE_NAMES == ("log_amount", "amount_to_avg_ratio", "hour_sin", "hour_cos", "tx_count_1h",
                             "tx_count_24h", "account_age_days", "is_new_beneficiary", "failed_24h")


def test_build_features_values():
    b = BehaviourSnapshot(history_amounts=(Decimal("50"), Decimal("150")), tx_count_1h=2, tx_count_24h=5,
                          account_age_days=12.5, failed_24h=1)
    f = build_features(pay("300.00", hour=6), b)
    assert f["log_amount"] == pytest.approx(math.log1p(300))
    assert f["amount_to_avg_ratio"] == pytest.approx(3.0)
    assert f["hour_sin"] == pytest.approx(1.0) and f["hour_cos"] == pytest.approx(0.0, abs=1e-9)
    assert (f["tx_count_1h"], f["tx_count_24h"], f["account_age_days"], f["failed_24h"]) == (2, 5, 12.5, 1)
    assert f["is_new_beneficiary"] == 1.0
    assert len(as_vector(f)) == 9


def test_feature_defaults_without_history_or_profiles():
    f = build_features(pay(), BehaviourSnapshot(is_known_beneficiary=True))
    assert f["amount_to_avg_ratio"] == 1.0 and f["account_age_days"] == UNKNOWN_AGE_DAYS
    assert f["is_new_beneficiary"] == 0.0
    f2 = build_features(pay(), BehaviourSnapshot(customer_age_days=3.0))
    assert f2["account_age_days"] == 3.0


def test_payment_facts_reject_float_amounts():
    with pytest.raises(TypeError):
        PaymentFacts(payment_id=uuid.uuid4(), payment_type="TRANSFER", amount=10.5, currency="USD",  # type: ignore
                     requested_at=datetime.now(UTC), customer_id=None)


HITS = [
    {"rule": "NEW_BENEFICIARY", "score": 10, "description": "First transfer to this beneficiary",
     "description_tr": "Bu alıcıya ilk transfer", "details": {}},
    {"rule": "LARGE_AMOUNT", "score": 30, "description": "Amount is large", "description_tr": "Tutar yüksek",
     "details": {}},
]


def test_build_explanation_bilingual_and_ranked():
    e = build_explanation(rule_hits=HITS, score=72, risk_level="HIGH", decision="REVIEW", anomaly_score=0.8,
                          anomaly_points=32, model_version="iforest-v1")
    assert e["summary"].startswith("Risk score 72/100 (HIGH) → manual review.")
    assert "large amount, new beneficiary" in e["summary"]
    assert e["summary_tr"].startswith("Risk skoru 72/100 (YÜKSEK) → İNCELEME.")
    assert e["top_factors"][0] == "Amount is large" and e["top_factors_tr"][0] == "Tutar yüksek"
    assert "anomaly score 0.80" in e["top_factors"][-1]
    assert e["rule_points"] == 40 and "Educational" in e["disclaimer"]


def test_build_explanation_without_factors_and_with_override():
    e = build_explanation(rule_hits=[], score=4, risk_level="LOW", decision="APPROVE", anomaly_score=0.1,
                          anomaly_points=4, model_version="iforest-v1")
    assert "No risk factors" in e["summary"] and e["top_factors"] == []
    anomaly_only = build_explanation(rule_hits=[], score=36, risk_level="MEDIUM", decision="APPROVE",
                                     anomaly_score=0.9, anomaly_points=36, model_version="m")
    assert "anomaly model" in anomaly_only["summary"]
    forced = build_explanation(rule_hits=[simulation_override_hit("REJECT", {})], score=85, risk_level="CRITICAL",
                               decision="REJECT", anomaly_score=None, anomaly_points=0, model_version="m")
    assert "failure simulation" in forced["summary"] and "simülasyonu" in forced["summary_tr"]


def test_template_narrative_has_both_languages():
    payload = {"payment_type": "TRANSFER", "amount": "9000.00", "currency": "USD", "risk_score": 72,
               "risk_level": "HIGH", "decision": "REVIEW", "rule_hits": HITS, "anomaly_score": 0.61,
               "anomaly_points": 24}
    text = template_narrative(payload)
    en, tr = text.split("\n---\n")
    assert "72/100 (HIGH)" in en and "LARGE_AMOUNT (+30)" in en and "0.61" in en
    assert "YÜKSEK" in tr and "Tutar yüksek" in tr
    empty = template_narrative({**payload, "rule_hits": [], "anomaly_score": None})
    assert "No rule fired" in empty and "Hiçbir kural" in empty
