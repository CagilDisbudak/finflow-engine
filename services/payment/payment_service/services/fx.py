"""FX rate book and single-use quotes (owned by the payment service).

Kur defteri ve tek kullanımlık teklifler (sahibi ödeme servisidir).

* ``fx_rates`` holds one mid rate per currency (units per 1 USD); admins change it through the API (audited).
* A quote freezes the client rate for ``fx_quote_ttl_seconds``; a transfer consumes it exactly once
  (row lock + ``used_at``), and its currencies / amount must match the transfer.
* The ledger service reads the same rates through ``GET /internal/v1/fx/rates`` for revaluation.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from finflow_common import fx
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.money import format_amount, validate_currency
from payment_service.models import FxQuote, FxRate


def current_rates(session: Session) -> dict[str, Decimal]:
    rows = session.execute(select(FxRate.currency, FxRate.mid_per_usd)).all()
    return fx.validate_rates({code: Decimal(rate) for code, rate in rows})


def rates_view(session: Session, spread_bps: int) -> dict[str, Any]:
    rows = session.execute(select(FxRate).order_by(FxRate.currency)).scalars().all()
    return {
        "base_currency": fx.BASE_CURRENCY,
        "spread_bps": spread_bps,
        "rates": {r.currency: f"{fx.parse_rate(r.mid_per_usd):f}" for r in rows},
        "updated_at": max((r.updated_at for r in rows), default=None),
        "educational": True,
    }


def set_rate(session: Session, currency: str, mid_rate: Decimal, *, actor: str, now: datetime) -> FxRate:
    """Change one mid rate (USD stays 1). / Tek bir orta kuru değiştirir (USD her zaman 1)."""
    currency = validate_currency(currency)
    if currency == fx.BASE_CURRENCY:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "The base currency rate is always 1")
    row = session.get(FxRate, currency, with_for_update=True)
    if row is None:  # pragma: no cover - the migration seeds every supported currency
        row = FxRate(currency=currency, mid_per_usd=mid_rate, updated_by=actor[:64])
        session.add(row)
    row.mid_per_usd = fx.parse_rate(mid_rate)
    row.updated_at = now
    row.updated_by = actor[:64]
    return row


def create_quote(session: Session, *, customer_id: uuid.UUID, source_currency: str, destination_currency: str,
                 amount: Decimal, spread_bps: int, ttl_seconds: int, now: datetime) -> FxQuote:
    try:
        quote = fx.make_quote(current_rates(session), amount, source_currency, destination_currency,
                              spread_bps=spread_bps, ttl_seconds=ttl_seconds, now=now)
    except fx.FxError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc), details={"code": exc.code}) from exc
    row = FxQuote(
        id=uuid.uuid4(), customer_id=customer_id, source_currency=quote.source_currency,
        destination_currency=quote.destination_currency, source_amount=quote.source_amount,
        mid_rate=quote.mid_rate, rate=quote.rate, destination_amount=quote.destination_amount,
        mid_destination_amount=quote.mid_destination_amount, spread_bps=spread_bps, expires_at=quote.expires_at,
        created_at=now,
    )
    session.add(row)
    return row


def consume_quote(session: Session, quote_id: uuid.UUID, *, customer_id: uuid.UUID, source_currency: str,
                  destination_currency: str, amount: Decimal, now: datetime) -> FxQuote:
    """Lock and mark a quote as used; every mismatch is FX_QUOTE_INVALID (no existence leak across customers).

    Teklifi kilitleyip kullanıldı olarak işaretler; her uyumsuzluk FX_QUOTE_INVALID döner."""
    row = session.execute(select(FxQuote).where(FxQuote.id == quote_id).with_for_update()).scalar_one_or_none()
    if row is None or row.customer_id != customer_id:
        raise ApiError(ErrorCode.FX_QUOTE_INVALID, "Unknown FX quote")
    if row.used_at is not None:
        raise ApiError(ErrorCode.FX_QUOTE_INVALID, "This FX quote has already been used",
                       details={"quote_id": str(row.id)})
    if row.expires_at <= now:
        raise ApiError(ErrorCode.FX_QUOTE_EXPIRED, "The FX quote has expired – request a new one",
                       details={"quote_id": str(row.id), "expired_at": row.expires_at.isoformat()})
    if (row.source_currency, row.destination_currency) != (source_currency, destination_currency) \
            or Decimal(row.source_amount) != Decimal(amount):
        raise ApiError(ErrorCode.FX_QUOTE_INVALID, "The FX quote does not match this transfer",
                       details={"quote_source_currency": row.source_currency,
                                "quote_destination_currency": row.destination_currency,
                                "quote_amount": format_amount(row.source_amount, row.source_currency)})
    row.used_at = now
    return row


def quote_view(row: FxQuote) -> dict[str, Any]:
    revenue = Decimal(row.mid_destination_amount) - Decimal(row.destination_amount)
    return {
        "id": row.id, "source_currency": row.source_currency, "destination_currency": row.destination_currency,
        "source_amount": format_amount(row.source_amount, row.source_currency),
        "destination_amount": format_amount(row.destination_amount, row.destination_currency),
        "rate": f"{fx.parse_rate(row.rate):f}", "mid_rate": f"{fx.parse_rate(row.mid_rate):f}",
        "spread_bps": row.spread_bps, "fx_revenue": format_amount(revenue, row.destination_currency),
        "expires_at": row.expires_at, "created_at": row.created_at,
    }
