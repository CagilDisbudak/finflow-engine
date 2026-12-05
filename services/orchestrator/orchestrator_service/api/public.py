"""Public saga endpoints (``/api/v1/sagas``, routed by the gateway). / Genel saga uç noktaları.

Authorization (docs/api.md §4, ARCHITECTURE §10.3) / Yetkilendirme:
* list – OPERATOR, AUDITOR, ADMIN;  stats – any staff role;  retry – ADMIN;
* detail – the payment owner (saga ``customer_id``) or staff. Other customers get ``404`` (no existence leak);
  customers see the step timeline without internal ``details`` (fraud scores, ledger ids stay staff-only).
  Müşteriler adım ayrıntılarını (dolandırıcılık skorları vb.) göremez; başkasının sagası için ``404`` döner.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from finflow_common.auth.principal import STAFF_ROLES, Principal
from finflow_common.errors import ApiError, ErrorCode, NotFound
from finflow_common.events.schemas import Role, SagaStatus, SagaType
from finflow_common.fastapi_support import Page, PageParams, page_params, require_roles
from sqlalchemy.orm import Session

from orchestrator_service.api.deps import get_principal, get_saga_service, get_session
from orchestrator_service.api.schemas import SagaItemsOut, SagaOut, SagaStatsOut, SagaStepOut, SagaSummaryOut
from orchestrator_service.domain.model import InvalidSagaOperation
from orchestrator_service.models import Saga
from orchestrator_service.repositories import SagaFilters, SagaRepository
from orchestrator_service.services.saga_service import SagaNotFound, SagaService

router = APIRouter(prefix="/api/v1/sagas", tags=["sagas"])

LIST_ROLES = (Role.OPERATOR, Role.AUDITOR, Role.ADMIN)

ListPrincipal = Annotated[Principal, Depends(require_roles(get_principal, *LIST_ROLES))]
StaffPrincipal = Annotated[Principal, Depends(require_roles(get_principal, *STAFF_ROLES))]
AdminPrincipal = Annotated[Principal, Depends(require_roles(get_principal, Role.ADMIN))]
AnyPrincipal = Annotated[Principal, Depends(get_principal)]
DbSession = Annotated[Session, Depends(get_session)]


def saga_out(row: Saga, *, include_details: bool = True) -> SagaOut:
    summary = SagaSummaryOut.model_validate(row).model_dump()
    steps = [SagaStepOut.model_validate(s) for s in row.steps]
    if not include_details:
        steps = [s.model_copy(update={"details": {}}) for s in steps]
    return SagaOut(**summary, steps=steps)


@router.get("", response_model=Page[SagaSummaryOut], summary="List sagas (staff)")
def list_sagas(
    _: ListPrincipal,
    session: DbSession,
    params: Annotated[PageParams, Depends(page_params)],
    status: SagaStatus | None = None,
    saga_type: SagaType | None = None,
    payment_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    ordering: Annotated[Literal["created_at", "-created_at", "updated_at", "-updated_at"], Query()] = "-created_at",
) -> Page[SagaSummaryOut]:
    filters = SagaFilters(status=status, saga_type=saga_type, payment_id=payment_id, date_from=date_from,
                          date_to=date_to, ordering=ordering)
    rows, total = SagaRepository(session).search(filters, offset=params.offset, limit=params.page_size)
    items = [SagaSummaryOut.model_validate(r) for r in rows]
    return Page[SagaSummaryOut].build(items, params.page, params.page_size, total)


@router.get("/stats", response_model=SagaStatsOut, summary="Saga counters (staff)")
def saga_stats(_: StaffPrincipal, session: DbSession) -> SagaStatsOut:
    return SagaStatsOut(**SagaRepository(session).stats())


@router.get("/{payment_id}", response_model=SagaItemsOut, summary="Sagas of one payment (owner or staff)")
def sagas_for_payment(payment_id: uuid.UUID, principal: AnyPrincipal, session: DbSession) -> SagaItemsOut:
    rows = SagaRepository(session).for_payment(payment_id)
    if not rows:
        raise NotFound("Saga")
    if principal.is_customer:
        # Object-level rule: only the payment's initiator; otherwise 404 (no existence leak).
        # Nesne düzeyi kural: yalnızca ödemeyi başlatan; aksi hâlde 404.
        if not any(principal.can_access_customer(r.customer_id) for r in rows):
            raise NotFound("Saga")
        rows = [r for r in rows if principal.can_access_customer(r.customer_id)]
        return SagaItemsOut(items=[saga_out(r, include_details=False) for r in rows])
    if not principal.is_staff:  # pragma: no cover - every role is either customer or staff
        raise NotFound("Saga")
    return SagaItemsOut(items=[saga_out(r) for r in rows])


@router.post("/{saga_id}/retry", response_model=SagaOut, summary="Resume a STUCK saga (ADMIN)")
def retry_saga(saga_id: uuid.UUID, principal: AdminPrincipal, session: DbSession,
               service: Annotated[SagaService, Depends(get_saga_service)]) -> SagaOut:
    try:
        with session.begin():
            row = service.retry(session, saga_id, principal)
    except SagaNotFound as exc:
        raise NotFound("Saga") from exc
    except InvalidSagaOperation as exc:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, str(exc)) from exc
    session.refresh(row)
    return saga_out(row)
