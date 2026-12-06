"""Request schemas (pydantic). Unknown fields are rejected; amounts must be JSON strings.

İstek şemaları. Bilinmeyen alanlar reddedilir; tutarlar JSON metni olmalıdır (``"200.00"``).
``finflow_common.money.PositiveAmount`` accepts JSON integers, so a stricter local type is used here:
JSON numbers (int or float) are rejected to rule out float parsing on any client.
Herhangi bir istemcide float ayrıştırmayı önlemek için JSON sayıları (tam sayı dahil) reddedilir.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from finflow_common.fx import FxRateValue
from finflow_common.money import CurrencyCode, MoneyError, format_amount, parse_amount
from payment_service.domain.rules import normalize_account_number


def _strict_amount(value: Any) -> Decimal:
    if not isinstance(value, str):
        raise MoneyError('Amounts must be JSON strings such as "200.00" (numbers are rejected)', "AMOUNT_NOT_STRING")
    return parse_amount(value)


#: Positive amount that only accepts JSON strings. / Yalnızca JSON metni kabul eden pozitif tutar.
StrictAmount = Annotated[
    Decimal,
    BeforeValidator(_strict_amount),
    PlainSerializer(lambda v: format_amount(v), return_type=str, when_used="always"),
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def _empty_text_is_none(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value


class TransferRequest(_Request):
    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID | None = None
    destination_account_number: str | None = Field(default=None, max_length=64)
    amount: StrictAmount
    currency: CurrencyCode
    description: str | None = Field(default=None, max_length=255)
    scheduled_for: datetime | None = None
    #: Required when the destination account has another currency. / Hedef hesap başka para birimindeyse zorunlu.
    fx_quote_id: uuid.UUID | None = None

    @field_validator("destination_account_number")
    @classmethod
    def _normalize_number(cls, value: str | None) -> str | None:
        return normalize_account_number(value) if value is not None else None

    @field_validator("scheduled_for")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @model_validator(mode="after")
    def _one_destination(self) -> TransferRequest:
        if (self.destination_account_id is None) == (self.destination_account_number is None):
            raise ValueError("Provide exactly one of destination_account_id or destination_account_number")
        return self


class AccountMoneyRequest(_Request):
    """Body of deposits and withdrawals. / Para yatırma ve çekme gövdesi."""

    account_id: uuid.UUID
    amount: StrictAmount
    currency: CurrencyCode
    description: str | None = Field(default=None, max_length=255)


class RefundRequest(_Request):
    amount: StrictAmount
    reason: str | None = Field(default=None, max_length=255)


class ReverseRequest(_Request):
    reason: str = Field(min_length=1, max_length=500)


class CancelRequest(_Request):
    reason: str | None = Field(default=None, max_length=500)


class FxQuoteRequest(_Request):
    source_currency: CurrencyCode
    destination_currency: CurrencyCode
    amount: StrictAmount  # in the source currency / kaynak para biriminde


class FxRateUpdate(_Request):
    mid_rate: FxRateValue  # units of the currency per 1 USD / 1 USD karşılığı birim
