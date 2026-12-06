"""FX rate book and quotes (``/api/v1/payments/fx``). Registered before the ``/{payment_id}`` routes.

Kur defteri ve teklifler. ``/{payment_id}`` yollarından önce kaydedilir.

| Endpoint | Roles |
|---|---|
| ``GET /fx/rates`` | any authenticated user |
| ``POST /fx/quotes`` | CUSTOMER |
| ``PUT /fx/rates/{currency}`` | ADMIN |
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from finflow_common.auth.principal import Principal
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import require_roles
from finflow_common.money import validate_currency
from payment_service.api.deps import customer_principal, get_payments, get_principal, request_context
from payment_service.api.schemas import FxQuoteRequest, FxRateUpdate
from payment_service.services.payments import PaymentApplicationService

router = APIRouter(prefix="/api/v1/payments/fx", tags=["fx"])
Service = Annotated[PaymentApplicationService, Depends(get_payments)]
admin_principal = require_roles(get_principal, Role.ADMIN)


@router.get("/rates", summary="Current FX mid rates / Güncel orta kurlar")
def get_rates(_: Annotated[Principal, Depends(get_principal)], service: Service) -> dict[str, Any]:
    return service.fx_rates()


@router.post("/quotes", status_code=201, summary="Quote a cross-currency transfer / Dövizli transfer teklifi")
def create_quote(body: FxQuoteRequest, request: Request,
                 principal: Annotated[Principal, Depends(customer_principal)], service: Service) -> dict[str, Any]:
    return service.create_fx_quote(request_context(request, principal), source_currency=body.source_currency,
                                   destination_currency=body.destination_currency, amount=body.amount)


@router.put("/rates/{currency}", summary="Set a mid rate (admin) / Orta kuru ayarla (yönetici)")
def set_rate(currency: str, body: FxRateUpdate, request: Request,
             principal: Annotated[Principal, Depends(admin_principal)], service: Service) -> dict[str, Any]:
    return service.set_fx_rate(request_context(request, principal), validate_currency(currency), body.mid_rate)
