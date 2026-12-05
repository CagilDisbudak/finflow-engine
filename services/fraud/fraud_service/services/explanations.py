"""Generate and store the (optional) LLM explanation of an alert. / Uyarının LLM açıklamasını üretir ve saklar.

The provider call happens **outside** any database transaction (it may take up to the 20 s timeout).
Sağlayıcı çağrısı veritabanı işlemi **dışında** yapılır.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from finflow_common.errors import NotFound
from fraud_service import repositories as repo
from fraud_service.models import FraudAlert, FraudAssessment
from fraud_service.services.llm import ExplanationGenerator, build_llm_payload


def explain_alert(session_factory: sessionmaker[Session], alert_id: uuid.UUID, generator: ExplanationGenerator,
                  *, refresh: bool = False) -> FraudAlert:
    with session_factory() as session:
        alert = repo.get_alert(session, alert_id)
        if alert is None:
            raise NotFound("Fraud alert")
        if alert.llm_explanation and not refresh:
            return alert
        assessment = repo.get_assessment(session, alert.assessment_id)
        if assessment is None:  # pragma: no cover - FK guarantees it
            raise NotFound("Fraud assessment")
        row = repo.get_settings_row(session)
        thresholds = repo.thresholds_from_row(row).as_dict()
        payload = build_llm_payload(assessment, alert, thresholds)
        enabled = bool(row.llm_enabled)

    result = generator.generate(payload, enabled=enabled)

    with session_factory.begin() as session:
        alert = repo.get_alert(session, alert_id, for_update=True)
        assert alert is not None
        alert.llm_explanation = result
        alert.updated_at = datetime.now(UTC)
        stored = session.get(FraudAssessment, alert.assessment_id)
        if stored is not None:
            stored.llm_explanation = result  # allowed by the immutability trigger / tetikleyici izin verir
    return alert
