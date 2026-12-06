"""Simulated foreign exchange: mid rates, client quotes, conversion and revaluation math.

Simüle döviz: orta kurlar, müşteri teklifleri, çevirme ve kur farkı (değerleme) hesapları.

* Rates are expressed as **units of a currency per 1 USD** (the base / reporting currency), 8 decimal places.
  Kurlar **1 USD karşılığı birim** olarak, 8 ondalık basamakla ifade edilir.
* The client rate is the cross mid rate minus a spread; the customer receives
  ``source_amount × client_rate`` rounded **down** to the destination currency's minor unit, and the difference to
  the mid-rate amount is the bank's FX revenue. / Müşteri kuru = orta kur − marj; aradaki fark bankanın geliridir.
* Everything is ``Decimal`` – no floats. / Her şey ``Decimal``, asla float.
* The rate book itself is owned by the payment service (database table, admin API); this module only holds the
  defaults and the pure math so every service computes identically.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BeforeValidator, PlainSerializer

from finflow_common.money import CURRENCY_EXPONENT, SUPPORTED_CURRENCIES, MoneyError, quantize, validate_currency

BASE_CURRENCY = "USD"
RATE_QUANTUM = Decimal("0.00000001")
#: Synthetic mid rates (units per 1 USD) – educational values, not market data. / Eğitim amaçlı sentetik kurlar.
DEFAULT_MID_RATES: dict[str, Decimal] = {
    "USD": Decimal("1"),
    "EUR": Decimal("0.92000000"),
    "GBP": Decimal("0.79000000"),
    "TRY": Decimal("34.50000000"),
}
DEFAULT_SPREAD_BPS = 50  # 0.50 %
DEFAULT_QUOTE_TTL_SECONDS = 60


class FxError(MoneyError):
    """FX-specific validation error. / Döviz doğrulama hatası."""


def parse_rate(value: Any) -> Decimal:
    """Positive decimal rate from a string/Decimal (never a float). / Pozitif kur (asla float değil)."""
    if isinstance(value, float) or isinstance(value, bool):
        raise FxError("FX rates must be strings or Decimals, not floats", "INVALID_RATE")
    try:
        rate = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise FxError(f"Invalid FX rate: {value!r}", "INVALID_RATE") from exc
    if not rate.is_finite() or rate <= 0:
        raise FxError("FX rate must be a positive number", "INVALID_RATE")
    return rate.quantize(RATE_QUANTUM, rounding=ROUND_HALF_EVEN)


#: Pydantic field type for an FX rate (string on the wire, 8 decimal places). / Kur alanı tipi.
FxRateValue = Annotated[
    Decimal,
    BeforeValidator(parse_rate),
    PlainSerializer(lambda v: f"{v:f}", return_type=str, when_used="always"),
]


def fx_position_ref(currency: str) -> str:
    """Bank FX position (clearing) account per currency, debit-normal. / Döviz pozisyon hesabı."""
    return f"SYSTEM:FX:{validate_currency(currency)}"


def fx_revenue_ref(currency: str) -> str:
    """FX spread revenue per currency, credit-normal. / Kur marjı geliri."""
    return f"SYSTEM:FX_REVENUE:{validate_currency(currency)}"


#: Base-currency revaluation pair (unrealised FX gain/loss). / Değerleme hesap çifti (gerçekleşmemiş kur farkı).
FX_REVALUATION_REF = f"SYSTEM:FX_REVAL:{BASE_CURRENCY}"
FX_PNL_REF = f"SYSTEM:FX_PNL:{BASE_CURRENCY}"


def _rate(value: Decimal) -> Decimal:
    return value.quantize(RATE_QUANTUM, rounding=ROUND_HALF_EVEN)


def validate_rates(rates: Mapping[str, Decimal]) -> dict[str, Decimal]:
    """Every supported currency needs a positive rate and USD must be exactly 1. / Kur tablosunu doğrular."""
    out: dict[str, Decimal] = {}
    for code in SUPPORTED_CURRENCIES:
        if code not in rates:
            raise FxError(f"Missing FX rate for {code}", "FX_RATE_MISSING")
        value = Decimal(rates[code])
        if value <= 0:
            raise FxError(f"FX rate for {code} must be positive", "FX_RATE_INVALID")
        out[code] = _rate(value)
    if out[BASE_CURRENCY] != Decimal(1):
        raise FxError("The base currency rate must be 1", "FX_RATE_INVALID")
    return out


def cross_mid_rate(rates: Mapping[str, Decimal], source: str, destination: str) -> Decimal:
    """Mid rate for 1 unit of ``source`` in ``destination``. / 1 birim kaynak paranın hedef paradaki orta kuru."""
    source, destination = validate_currency(source), validate_currency(destination)
    return _rate(Decimal(rates[destination]) / Decimal(rates[source]))


def client_rate(mid: Decimal, spread_bps: int) -> Decimal:
    """Mid rate minus the spread, rounded down (never in the customer's favour by rounding)."""
    if not 0 <= spread_bps < 10_000:
        raise FxError("spread must be between 0 and 9999 basis points", "FX_SPREAD_INVALID")
    return (mid * (Decimal(10_000 - spread_bps) / Decimal(10_000))).quantize(RATE_QUANTUM, rounding=ROUND_DOWN)


def convert(amount: Decimal, rate: Decimal, destination: str) -> Decimal:
    """``amount × rate`` rounded down to the destination minor unit. / Hedef birime aşağı yuvarlanır."""
    exponent = CURRENCY_EXPONENT[validate_currency(destination)]
    return (Decimal(amount) * Decimal(rate)).quantize(Decimal(1).scaleb(-exponent), rounding=ROUND_DOWN)


@dataclass(frozen=True)
class FxQuote:
    source_currency: str
    destination_currency: str
    source_amount: Decimal
    mid_rate: Decimal
    rate: Decimal  # client rate / müşteri kuru
    destination_amount: Decimal  # what the beneficiary receives / alıcıya geçen tutar
    mid_destination_amount: Decimal  # value at mid rate / orta kurdan değer
    spread_bps: int
    expires_at: datetime

    @property
    def revenue(self) -> Decimal:
        """Bank FX revenue in the destination currency. / Hedef para biriminde banka kur geliri."""
        return self.mid_destination_amount - self.destination_amount


def make_quote(
    rates: Mapping[str, Decimal],
    source_amount: Decimal,
    source: str,
    destination: str,
    *,
    spread_bps: int = DEFAULT_SPREAD_BPS,
    ttl_seconds: int = DEFAULT_QUOTE_TTL_SECONDS,
    now: datetime,
) -> FxQuote:
    """Price ``source_amount`` (source currency) into ``destination``. / Kaynak tutarı hedef paraya fiyatlar."""
    source, destination = validate_currency(source), validate_currency(destination)
    if source == destination:
        raise FxError("Source and destination currency are the same", "FX_SAME_CURRENCY")
    amount = quantize(Decimal(source_amount), source)
    if amount <= 0:
        raise FxError("Amount must be greater than zero", "ZERO_AMOUNT")
    mid = cross_mid_rate(rates, source, destination)
    rate = client_rate(mid, spread_bps)
    dest_amount = convert(amount, rate, destination)
    if dest_amount <= 0:
        raise FxError("Amount is too small to convert", "FX_AMOUNT_TOO_SMALL")
    return FxQuote(
        source_currency=source,
        destination_currency=destination,
        source_amount=amount,
        mid_rate=mid,
        rate=rate,
        destination_amount=dest_amount,
        mid_destination_amount=convert(amount, mid, destination),
        spread_bps=spread_bps,
        expires_at=now + timedelta(seconds=ttl_seconds),
    )


def base_value(amount: Decimal, currency: str, rates: Mapping[str, Decimal]) -> Decimal:
    """Value of ``amount`` in the base currency (USD) at ``rates``, banker's rounding. / USD karşılığı."""
    currency = validate_currency(currency)
    return quantize(Decimal(amount) / Decimal(rates[currency]), BASE_CURRENCY)
