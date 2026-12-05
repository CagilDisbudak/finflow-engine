"""Aggregate fraud statistics for dashboards. / Gösterge panelleri için dolandırıcılık istatistikleri."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fraud_service import repositories as repo
from fraud_service.models import FraudAlert, FraudAssessment

LEVELS = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
DECISIONS = ("APPROVE", "REVIEW", "REJECT")
ALERT_STATUSES = ("OPEN", "APPROVED", "REJECTED", "AUTO_APPROVED", "AUTO_REJECTED")


def fraud_stats(session: Session) -> dict[str, Any]:
    levels = repo.count_by(session, FraudAssessment.risk_level)
    decisions = repo.count_by(session, FraudAssessment.decision)
    statuses = repo.count_by(session, FraudAlert.status)
    forced = session.execute(
        select(func.count()).select_from(FraudAssessment).where(FraudAssessment.forced_by_simulation.is_(True))
    ).scalar_one()
    return {
        "risk_distribution": {lvl: levels.get(lvl, 0) for lvl in LEVELS},
        "decisions": {d: decisions.get(d, 0) for d in DECISIONS},
        "alerts_by_status": {s: statuses.get(s, 0) for s in ALERT_STATUSES},
        "open_alerts": statuses.get("OPEN", 0),
        "total_assessments": sum(levels.values()),
        "forced_by_simulation": int(forced),
    }
