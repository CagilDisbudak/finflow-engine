"""Manual review of OPEN alerts by fraud analysts. / Analistlerin OPEN uyarıları manuel incelemesi.

The alert update, ``fraud.reviewed`` (which resumes the parked saga) and the audit record are written in
**one** transaction. / Uyarı güncellemesi, ``fraud.reviewed`` ve denetim kaydı **tek** işlemde yazılır.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode, NotFound
from finflow_common.events import new_event
from finflow_common.events.schemas import FraudReviewed, ReviewDecision
from fraud_service import SERVICE_NAME
from fraud_service import repositories as repo
from fraud_service.db import messaging
from fraud_service.models import FraudAlert

STATUS_BY_DECISION = {ReviewDecision.APPROVE: "APPROVED", ReviewDecision.REJECT: "REJECTED"}


def review_alert(session: Session, alert_id: uuid.UUID, decision: ReviewDecision, notes: str | None,
                 principal: Principal, ip: str | None = None) -> FraudAlert:
    alert = repo.get_alert(session, alert_id, for_update=True)
    if alert is None:
        raise NotFound("Fraud alert")
    if alert.status != "OPEN":
        raise ApiError(ErrorCode.CONFLICT, "Only OPEN alerts can be reviewed", details={"status": alert.status})
    now = datetime.now(UTC)
    alert.status = STATUS_BY_DECISION[decision]
    alert.reviewer_id = principal.user_id
    alert.review_notes = notes
    alert.reviewed_at = now
    alert.updated_at = now
    payload = FraudReviewed(payment_id=alert.payment_id, alert_id=alert.id, saga_id=alert.saga_id, decision=decision,
                            reviewer_id=principal.user_id, notes=notes, reviewed_at=now)
    # Same correlation id as the saga so the whole flow can be traced. / Saga ile aynı korelasyon kimliği.
    messaging.add(session, new_event("fraud.reviewed", payload, producer=SERVICE_NAME, key=str(alert.payment_id),
                                     correlation_id=alert.correlation_id))
    messaging.add(session, audit_event(
        service=SERVICE_NAME, action="fraud.alert.review", resource_type="fraud_alert", resource_id=alert.id,
        principal=principal, ip=ip,
        details={"decision": str(decision), "payment_id": str(alert.payment_id), "risk_level": alert.risk_level,
                 "risk_score": alert.risk_score},
    ))
    session.flush()
    return alert
