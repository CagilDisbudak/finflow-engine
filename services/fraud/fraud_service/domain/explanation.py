"""Deterministic, bilingual explanations of an assessment. / Bir değerlendirmenin deterministik, iki dilli açıklaması.

* :func:`build_explanation` – structured ``{summary, summary_tr, top_factors, top_factors_tr, ...}`` stored
  with every assessment. / Her değerlendirmeyle saklanan yapılandırılmış açıklama.
* :func:`template_narrative` – plain-text EN + TR narrative used when no LLM is configured or the LLM fails.
  / LLM yoksa veya hata verirse kullanılan düz metin anlatım.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fraud_service import EDUCATIONAL_DISCLAIMER, EDUCATIONAL_DISCLAIMER_TR
from fraud_service.domain.rules import RULE_LABELS, SIMULATION_OVERRIDE

LEVEL_TR = {"LOW": "DÜŞÜK", "MEDIUM": "ORTA", "HIGH": "YÜKSEK", "CRITICAL": "KRİTİK"}
DECISION_TR = {"APPROVE": "ONAY", "REVIEW": "İNCELEME", "REJECT": "RET"}
DECISION_EN = {"APPROVE": "approve", "REVIEW": "manual review", "REJECT": "reject"}

#: Anomaly points from which the model is listed as a factor. / Modelin etken olarak listelendiği eşik.
ANOMALY_FACTOR_MIN_POINTS = 10


def _hit_value(hit: Any, key: str) -> Any:
    return hit.get(key) if isinstance(hit, dict) else getattr(hit, key)


def build_explanation(
    *,
    rule_hits: Sequence[Any],
    score: int,
    risk_level: str,
    decision: str,
    anomaly_score: float | None,
    anomaly_points: int,
    model_version: str,
    max_factors: int = 3,
) -> dict[str, Any]:
    """Structured explanation (rule hits may be ``RuleHit`` models or dicts). / Yapılandırılmış açıklama."""
    level, dec = str(risk_level), str(decision)
    ranked = sorted(
        (h for h in rule_hits if _hit_value(h, "rule") != SIMULATION_OVERRIDE),
        key=lambda h: (-int(_hit_value(h, "score")), str(_hit_value(h, "rule"))),
    )
    factors = [str(_hit_value(h, "description")) for h in ranked[:max_factors]]
    factors_tr = [str(_hit_value(h, "description_tr") or _hit_value(h, "description")) for h in ranked[:max_factors]]
    if anomaly_score is not None and anomaly_points >= ANOMALY_FACTOR_MIN_POINTS:
        factors.append(f"Unusual combination of behavioural features (anomaly score {anomaly_score:.2f})")
        factors_tr.append(f"Davranışsal özniteliklerin olağandışı birleşimi (anomali skoru {anomaly_score:.2f})")
    labels = [RULE_LABELS.get(str(_hit_value(h, "rule")), (str(_hit_value(h, "rule")),) * 2) for h in ranked]
    forced = any(_hit_value(h, "rule") == SIMULATION_OVERRIDE for h in rule_hits)

    if labels:
        main_en = "Main factors: " + ", ".join(lbl[0] for lbl in labels[:max_factors]) + "."
        main_tr = "Başlıca etkenler: " + ", ".join(lbl[1] for lbl in labels[:max_factors]) + "."
    elif anomaly_points >= ANOMALY_FACTOR_MIN_POINTS:
        main_en = "No rule fired; the anomaly model found the behaviour unusual."
        main_tr = "Hiçbir kural tetiklenmedi; anomali modeli davranışı olağandışı buldu."
    else:
        main_en = "No risk factors detected."
        main_tr = "Risk etkeni tespit edilmedi."
    summary = f"Risk score {score}/100 ({level}) → {DECISION_EN.get(dec, dec)}. {main_en}"
    summary_tr = f"Risk skoru {score}/100 ({LEVEL_TR.get(level, level)}) → {DECISION_TR.get(dec, dec)}. {main_tr}"
    if forced:
        summary += " The decision was forced by the failure simulation."
        summary_tr += " Karar hata simülasyonu tarafından zorlandı."
    return {
        "summary": summary,
        "summary_tr": summary_tr,
        "top_factors": factors,
        "top_factors_tr": factors_tr,
        "rule_points": sum(int(_hit_value(h, "score")) for h in rule_hits),
        "anomaly_points": anomaly_points,
        "model_version": model_version,
        "disclaimer": EDUCATIONAL_DISCLAIMER,
        "disclaimer_tr": EDUCATIONAL_DISCLAIMER_TR,
    }


def template_narrative(payload: dict[str, Any]) -> str:
    """Deterministic EN + TR narrative from the (non-PII) LLM payload. / LLM girdisinden deterministik anlatım."""
    level = str(payload.get("risk_level"))
    decision = str(payload.get("decision"))
    score = payload.get("risk_score")
    hits = list(payload.get("rule_hits") or [])
    anomaly = payload.get("anomaly_score")
    en_lines = [
        f"This {payload.get('payment_type', 'payment').lower()} of {payload.get('amount')} {payload.get('currency')} "
        f"received a risk score of {score}/100 ({level}); "
        f"the automated outcome is {DECISION_EN.get(decision, decision)}."
    ]
    tr_lines = [
        f"{payload.get('amount')} {payload.get('currency')} tutarındaki bu ödeme {score}/100 risk skoru aldı "
        f"({LEVEL_TR.get(level, level)}); otomatik sonuç: {DECISION_TR.get(decision, decision)}."
    ]
    if hits:
        en_lines.append("Rules that fired: " + "; ".join(f"{h['rule']} (+{h['score']}): {h['description']}"
                                                         for h in hits) + ".")
        tr_lines.append("Tetiklenen kurallar: " + "; ".join(
            f"{h['rule']} (+{h['score']}): {h.get('description_tr') or h['description']}" for h in hits) + ".")
    else:
        en_lines.append("No rule fired.")
        tr_lines.append("Hiçbir kural tetiklenmedi.")
    if anomaly is not None:
        en_lines.append(f"The Isolation Forest anomaly score is {float(anomaly):.2f} on a 0–1 scale "
                        f"({payload.get('anomaly_points', 0)} points).")
        tr_lines.append(f"Isolation Forest anomali skoru 0–1 ölçeğinde {float(anomaly):.2f} "
                        f"({payload.get('anomaly_points', 0)} puan).")
    en_lines.append("An analyst makes the final call; this text does not change any decision. "
                    + EDUCATIONAL_DISCLAIMER)
    tr_lines.append("Son kararı analist verir; bu metin hiçbir kararı değiştirmez. " + EDUCATIONAL_DISCLAIMER_TR)
    return " ".join(en_lines) + "\n---\n" + " ".join(tr_lines)
