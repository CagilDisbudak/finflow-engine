"""Public ledger API (``/api/v1/ledger``, routed by the gateway). / Genel defter API'si.

| Endpoint | Roles |
|---|---|
| ``GET /entries`` · ``GET /entries/{id}`` | customer (own lines), staff |
| ``GET /accounts`` | staff |
| ``GET /accounts/{account_ref}/balance`` | owner, staff |
| ``GET /trial-balance`` | OPERATOR, AUDITOR, ADMIN |
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import EntryType
from finflow_common.fastapi_support import Page, PageParams, page_params
from finflow_common.money import MoneyError, validate_currency
from sqlalchemy.orm import Session

from ledger_service.api.deps import (
    get_principal,
    get_session,
    get_shard_sessions,
    get_snapshot_shard_sessions,
    require_staff,
    require_trial_balance,
)
from ledger_service.api.schemas import AccountBalanceOut, EntryOut, LedgerAccountOut, TrialBalanceOut
from ledger_service.domain.posting import AccountClass
from ledger_service.repositories import AccountFilters, EntryFilters
from ledger_service.services import queries

router = APIRouter(prefix="/api/v1/ledger", tags=["ledger"])

SessionDep = Annotated[Session, Depends(get_session)]
ShardsDep = Annotated[dict[int, Session], Depends(get_shard_sessions)]
SnapshotShardsDep = Annotated[dict[int, Session], Depends(get_snapshot_shard_sessions)]


def _currency(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return validate_currency(value)
    except MoneyError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc), details={"field": "currency"}) from exc


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


@router.get("/entries", response_model=Page[EntryOut], summary="List journal entries / Yevmiye kayıtları")
def list_entries(
    session: ShardsDep,
    principal: Annotated[Principal, Depends(get_principal)],
    page: Annotated[PageParams, Depends(page_params)],
    account_id: Annotated[str | None, Query(max_length=64, description="Ledger account_ref (account UUID)")] = None,
    payment_id: uuid.UUID | None = None,
    reference: Annotated[str | None, Query(max_length=100)] = None,
    entry_type: EntryType | None = None,
    currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    ordering: Literal["posted_at", "-posted_at"] = "-posted_at",
) -> Page[EntryOut]:
    filters = EntryFilters(
        account_ref=account_id,
        payment_id=payment_id,
        reference=reference,
        entry_type=entry_type.value if entry_type else None,
        currency=_currency(currency),
        date_from=_utc(date_from),
        date_to=_utc(date_to),
        descending=ordering == "-posted_at",
    )
    return queries.list_entries(session, principal, filters, page)


@router.get("/entries/{entry_id}", response_model=EntryOut, summary="Journal entry detail / Kayıt detayı")
def get_entry(
    entry_id: uuid.UUID,
    session: ShardsDep,
    principal: Annotated[Principal, Depends(get_principal)],
) -> EntryOut:
    return queries.get_entry(session, principal, entry_id)


@router.get("/accounts", response_model=Page[LedgerAccountOut], summary="Ledger accounts / Defter hesapları")
def list_accounts(
    session: ShardsDep,
    _: Annotated[Principal, Depends(require_staff)],
    page: Annotated[PageParams, Depends(page_params)],
    currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
    account_class: AccountClass | None = None,
    customer_id: uuid.UUID | None = None,
    search: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[LedgerAccountOut]:
    filters = AccountFilters(
        currency=_currency(currency),
        account_class=account_class.value if account_class else None,
        customer_id=customer_id,
        search=search or None,
    )
    return queries.list_accounts(session, filters, page)


@router.get("/accounts/{account_ref}/balance", response_model=AccountBalanceOut,
            summary="Ledger account balance / Defter hesabı bakiyesi")
def account_balance(
    account_ref: str,
    principal: Annotated[Principal, Depends(get_principal)],
    session: SnapshotShardsDep,
) -> AccountBalanceOut:
    return queries.account_balance(session, principal, account_ref)


@router.get("/trial-balance", response_model=TrialBalanceOut, summary="Trial balance / Mizan")
def trial_balance(
    _: Annotated[Principal, Depends(require_trial_balance)],
    session: SnapshotShardsDep,
) -> TrialBalanceOut:
    return queries.trial_balance(session)
