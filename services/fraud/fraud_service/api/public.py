"""Public fraud API (docs/api.md §6), mounted at ``/api/v1/fraud``. / Herkese açık dolandırıcılık API'si.

Roles / Roller: FRAUD_ANALYST & ADMIN read-write; OPERATOR & AUDITOR read-only; settings ADMIN only;
customers have no access. / Müşterilerin erişimi yoktur.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from finflow_common.auth.principal import Principal
from finflow_common.errors import NotFound
from finflow_common.events.schemas import RiskLevel
from finflow_common.fastapi_support import Page, PageParams, page_params
from fraud_service import repositories as repo
from fraud_service.api.deps import (
    client_ip,
    get_explanation_generator,
    get_model,
    get_session,
    require_admin,
    require_reader,
    require_writer,
)
from fraud_service.api.schemas import (
    AlertOut,
    AssessmentOut,
    ReviewIn,
    SettingsOut,
    SettingsUpdate,
    StatsOut,
    model_info,
)
from fraud_service.config import get_settings
from fraud_service.db import SessionLocal
from fraud_service.ml.model import RULES_ONLY_VERSION, AnomalyModel
from fraud_service.services import settings_service
from fraud_service.services.explanations import explain_alert
from fraud_service.services.llm import ExplanationGenerator
from fraud_service.services.review import review_alert
from fraud_service.services.stats import fraud_stats

router = APIRouter(tags=["fraud"])

AlertStatus = Literal["OPEN", "APPROVED", "REJECTED", "AUTO_APPROVED", "AUTO_REJECTED"]
SessionDep = Annotated[Session, Depends(get_session)]
ModelDep = Annotated[AnomalyModel | None, Depends(get_model)]
Reader = Annotated[Principal, Depends(require_reader)]
Writer = Annotated[Principal, Depends(require_writer)]
Admin = Annotated[Principal, Depends(require_admin)]


@router.get("/alerts", response_model=Page[AlertOut])
def list_alerts(
    _: Reader,
    session: SessionDep,
    model: ModelDep,
    params: Annotated[PageParams, Depends(page_params)],
    status: AlertStatus | None = None,
    risk_level: RiskLevel | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> Page[AlertOut]:
    rows, total = repo.list_alerts(session, status=status, risk_level=str(risk_level) if risk_level else None,
                                   date_from=date_from, date_to=date_to, search=search, offset=params.offset,
                                   limit=params.page_size)
    return Page[AlertOut].build([AlertOut.build(a, model) for a in rows], params.page, params.page_size, total)


@router.get("/alerts/{alert_id}", response_model=AlertOut)
def get_alert(alert_id: uuid.UUID, _: Reader, session: SessionDep, model: ModelDep) -> AlertOut:
    alert = repo.get_alert(session, alert_id)
    if alert is None:
        raise NotFound("Fraud alert")
    return AlertOut.build(alert, model)


@router.post("/alerts/{alert_id}/review", response_model=AlertOut)
def review(alert_id: uuid.UUID, body: ReviewIn, principal: Writer, session: SessionDep, model: ModelDep,
           request: Request) -> AlertOut:
    alert = review_alert(session, alert_id, body.decision, body.notes, principal, ip=client_ip(request))
    session.commit()
    return AlertOut.build(alert, model)


@router.post("/alerts/{alert_id}/explain", response_model=AlertOut)
def explain(
    alert_id: uuid.UUID,
    _: Writer,
    model: ModelDep,
    generator: Annotated[ExplanationGenerator, Depends(get_explanation_generator)],
    refresh: bool = False,
) -> AlertOut:
    alert = explain_alert(SessionLocal, alert_id, generator, refresh=refresh)
    return AlertOut.build(alert, model)


@router.get("/assessments/{payment_id}", response_model=AssessmentOut)
def get_assessment(payment_id: uuid.UUID, _: Reader, session: SessionDep, model: ModelDep) -> AssessmentOut:
    assessment = repo.get_assessment_by_payment(session, payment_id)
    if assessment is None:
        raise NotFound("Fraud assessment")
    return AssessmentOut.build(assessment, repo.get_alert_by_assessment(session, assessment.id), model)


@router.get("/stats", response_model=StatsOut)
def stats(_: Reader, session: SessionDep, model: ModelDep) -> StatsOut:
    version = model.version if model is not None else RULES_ONLY_VERSION
    return StatsOut(**fraud_stats(session), model=model_info(version, model, with_metrics=True))


@router.get("/settings", response_model=SettingsOut)
def read_settings(_: Admin, session: SessionDep) -> SettingsOut:
    return SettingsOut.build(settings_service.get_settings(session), get_settings().fraud_llm_provider)


@router.put("/settings", response_model=SettingsOut)
def update_settings(body: SettingsUpdate, principal: Admin, session: SessionDep, request: Request) -> SettingsOut:
    # Attribute access keeps Decimal amounts (model_dump would serialise them to strings).
    changes = {name: getattr(body, name) for name in body.model_fields_set if getattr(body, name) is not None}
    row = settings_service.update_settings(session, changes, principal, ip=client_ip(request))
    session.commit()
    return SettingsOut.build(row, get_settings().fraud_llm_provider)
