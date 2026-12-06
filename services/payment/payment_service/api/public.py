"""Public payment API (``/api/v1/payments``, docs/api.md §3). Routers stay thin.

Genel ödeme API'si. Yönlendiriciler incedir; iş mantığı uygulama servisindedir.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import PaymentStatus, PaymentType
from finflow_common.fastapi_support import Page, PageParams, page_params
from payment_service.api.deps import (
    build_scope,
    customer_principal,
    deposit_principal,
    get_payments,
    get_principal,
    idempotency_key,
    operator_principal,
    request_context,
)
from payment_service.api.schemas import (
    AccountMoneyRequest,
    CancelRequest,
    RefundRequest,
    ReverseRequest,
    TransferRequest,
)
from payment_service.domain.idempotency import REPLAYED_HEADER
from payment_service.repositories import ORDERING_FIELDS, PaymentListCriteria
from payment_service.services.idempotency import IdempotentResult
from payment_service.services.payments import PaymentApplicationService
from payment_service.views import PaymentDetailView, PaymentView

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])

Service = Annotated[PaymentApplicationService, Depends(get_payments)]
IdemKey = Annotated[str, Depends(idempotency_key)]
AnyPrincipal = Annotated[Principal, Depends(get_principal)]
CustomerPrincipal = Annotated[Principal, Depends(customer_principal)]
DepositPrincipal = Annotated[Principal, Depends(deposit_principal)]
OperatorPrincipal = Annotated[Principal, Depends(operator_principal)]

_ERRORS: dict[int | str, dict[str, Any]] = {
    400: {"description": "VALIDATION_ERROR"},
    401: {"description": "AUTHENTICATION_REQUIRED / TOKEN_INVALID"},
    403: {"description": "PERMISSION_DENIED"},
    404: {"description": "NOT_FOUND"},
    409: {"description": "IDEMPOTENCY_KEY_REUSED / INVALID_STATE_TRANSITION / PAYMENT_NOT_CANCELLABLE"},
    422: {"description": "CURRENCY_MISMATCH / ACCOUNT_NOT_ACTIVE / BUSINESS_RULE_VIOLATION / "
                         "REFUND_EXCEEDS_ORIGINAL / FX_QUOTE_REQUIRED / FX_QUOTE_INVALID / FX_QUOTE_EXPIRED"},
    428: {"description": "IDEMPOTENCY_KEY_REQUIRED"},
}


def _idempotent(result: IdempotentResult) -> JSONResponse:
    headers = {REPLAYED_HEADER: "true"} if result.replayed else None
    return JSONResponse(result.body, status_code=result.status_code, headers=headers)


@router.post("/transfers", status_code=202, response_model=PaymentView, responses=_ERRORS)
def create_transfer(body: TransferRequest, request: Request, principal: CustomerPrincipal, key: IdemKey,
                    service: Service) -> JSONResponse:
    """Account → account transfer (wallet → wallet becomes ``WALLET_TRANSFER``). / Transfer oluştur."""
    scope = build_scope(request, principal, key, "transfer.create", body)
    result = service.create_transfer(
        request_context(request, principal), scope, source_account_id=body.source_account_id,
        destination_account_id=body.destination_account_id,
        destination_account_number=body.destination_account_number, amount=body.amount, currency=body.currency,
        description=body.description, scheduled_for=body.scheduled_for, fx_quote_id=body.fx_quote_id,
    )
    return _idempotent(result)


@router.post("/deposits", status_code=202, response_model=PaymentView, responses=_ERRORS)
def create_deposit(body: AccountMoneyRequest, request: Request, principal: DepositPrincipal, key: IdemKey,
                   service: Service) -> JSONResponse:
    """Simulated cash-in. / Simüle para yatırma."""
    scope = build_scope(request, principal, key, "deposit.create", body)
    result = service.create_deposit(request_context(request, principal), scope, account_id=body.account_id,
                                    amount=body.amount, currency=body.currency, description=body.description)
    return _idempotent(result)


@router.post("/withdrawals", status_code=202, response_model=PaymentView, responses=_ERRORS)
def create_withdrawal(body: AccountMoneyRequest, request: Request, principal: CustomerPrincipal, key: IdemKey,
                      service: Service) -> JSONResponse:
    """Simulated cash-out. / Simüle para çekme."""
    scope = build_scope(request, principal, key, "withdrawal.create", body)
    result = service.create_withdrawal(request_context(request, principal), scope, account_id=body.account_id,
                                       amount=body.amount, currency=body.currency, description=body.description)
    return _idempotent(result)


def _parse_when(value: str | None, name: str, *, end_of_day: bool = False) -> datetime | None:
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, f"{name} must be an ISO-8601 date or datetime") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if end_of_day and len(text) == 10:  # date only → inclusive end of that day
        parsed += timedelta(days=1)
    return parsed


@router.get("", response_model=Page[PaymentView], responses=_ERRORS)
def list_payments(
    request: Request,
    principal: AnyPrincipal,
    pagination: Annotated[PageParams, Depends(page_params)],
    service: Service,
    status: Annotated[str | None, Query(description="Comma-separated statuses")] = None,
    payment_type: PaymentType | None = None,
    account_id: uuid.UUID | None = None,
    initiator_id: uuid.UUID | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    ordering: str = "-created_at",
) -> Page[PaymentView]:
    """Customers: payments they initiated or that touch their accounts. Staff: all.

    Müşteriler: başlattıkları veya hesaplarına dokunan ödemeler. Personel: tümü.
    """
    statuses: list[str] = []
    for raw in (status or "").split(","):
        if raw.strip():
            try:
                statuses.append(PaymentStatus(raw.strip().upper()).value)
            except ValueError as exc:
                raise ApiError(ErrorCode.VALIDATION_ERROR, f"Unknown status {raw.strip()!r}") from exc
    if ordering.lstrip("-") not in ORDERING_FIELDS:
        raise ApiError(ErrorCode.VALIDATION_ERROR, f"ordering must be one of {sorted(ORDERING_FIELDS)} "
                       "(prefix with '-' for descending)")
    criteria = PaymentListCriteria(
        statuses=statuses, payment_type=payment_type.value if payment_type else None, account_id=account_id,
        initiator_id=initiator_id, date_from=_parse_when(date_from, "date_from"),
        date_to=_parse_when(date_to, "date_to", end_of_day=True), search=search or None, ordering=ordering,
    )
    items, total = service.list(request_context(request, principal), criteria, page=pagination.page,
                                page_size=pagination.page_size)
    return Page[PaymentView].build(items, pagination.page, pagination.page_size, total)


@router.get("/{payment_id}", response_model=PaymentDetailView, responses=_ERRORS)
def get_payment(payment_id: uuid.UUID, request: Request, principal: AnyPrincipal,
                service: Service) -> PaymentDetailView:
    """Payment with its full status history. / Ödeme ve tüm durum geçmişi."""
    return service.get(request_context(request, principal), payment_id)


@router.post("/{payment_id}/cancel", response_model=PaymentView, responses={**_ERRORS, 202: {"model": PaymentView}})
def cancel_payment(payment_id: uuid.UUID, request: Request, principal: AnyPrincipal, service: Service,
                   body: CancelRequest | None = None) -> JSONResponse:
    """200 = cancelled, 202 = cancellation requested, 409 = not cancellable. / İptal."""
    code, payload = service.cancel(request_context(request, principal), payment_id,
                                   reason=body.reason if body else None)
    return JSONResponse(payload, status_code=code)


@router.post("/{payment_id}/reverse", status_code=202, response_model=PaymentView, responses=_ERRORS)
def reverse_payment(payment_id: uuid.UUID, body: ReverseRequest, request: Request, principal: OperatorPrincipal,
                    key: IdemKey, service: Service) -> JSONResponse:
    """OPERATOR/ADMIN: reverse a completed payment (status REVERSING). / Tamamlanan ödemeyi ters çevir."""
    scope = build_scope(request, principal, key, f"payment.reverse:{payment_id}", body)
    return _idempotent(service.reverse(request_context(request, principal), scope, payment_id, reason=body.reason))


@router.post("/{payment_id}/refund", status_code=202, response_model=PaymentView, responses=_ERRORS)
def refund_payment(payment_id: uuid.UUID, body: RefundRequest, request: Request, principal: CustomerPrincipal,
                   key: IdemKey, service: Service) -> JSONResponse:
    """Recipient refunds (part of) a completed transfer. / Alıcı tamamlanan transferi (kısmen) iade eder."""
    scope = build_scope(request, principal, key, f"payment.refund:{payment_id}", body)
    return _idempotent(service.refund(request_context(request, principal), scope, payment_id, amount=body.amount,
                                      reason=body.reason))
