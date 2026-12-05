"""Read/update the editable fraud thresholds. / Düzenlenebilir dolandırıcılık eşiklerini okur/günceller."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode
from fraud_service import SERVICE_NAME
from fraud_service import repositories as repo
from fraud_service.db import messaging
from fraud_service.domain.thresholds import FraudThresholds
from fraud_service.models import FraudSettingsRow


def get_settings(session: Session) -> FraudSettingsRow:
    return repo.get_settings_row(session)


def update_settings(session: Session, changes: dict[str, Any], principal: Principal,
                    ip: str | None = None) -> FraudSettingsRow:
    row = repo.get_settings_row(session, for_update=True)
    current = repo.thresholds_from_row(row).as_dict()
    unknown = set(changes) - set(current)
    if unknown:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Unknown settings", details={"fields": sorted(unknown)})
    merged = {**current, **changes}
    try:
        FraudThresholds(**merged)  # validates ordering and types / sıralama ve tipleri doğrular
    except (TypeError, ValueError) as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    before = {k: current[k] for k in changes}
    for key, value in changes.items():
        setattr(row, key, value)
    row.updated_at = datetime.now(UTC)
    row.updated_by = principal.user_id
    messaging.add(session, audit_event(
        service=SERVICE_NAME, action="fraud.settings.update", resource_type="fraud_settings", resource_id="1",
        principal=principal, ip=ip,
        details={"before": {k: str(v) for k, v in before.items()}, "after": {k: str(v) for k, v in changes.items()}},
    ))
    session.flush()
    return row
