"""Money primitives. Floats are never accepted.

Para birimi yardımcıları. Kayan noktalı sayılar (float) asla kabul edilmez.
All monetary values are ``decimal.Decimal`` in Python, ``NUMERIC(20,4)`` in PostgreSQL and strings in
JSON. ``parse_amount`` is the single entry point for untrusted input.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BeforeValidator, PlainSerializer

#: ISO 4217 currencies supported by the simulation and their minor-unit exponent.
#: Simülasyonda desteklenen ISO 4217 para birimleri ve ondalık basamak sayıları.
CURRENCY_EXPONENT: dict[str, int] = {"USD": 2, "EUR": 2, "GBP": 2, "TRY": 2}
SUPPORTED_CURRENCIES: frozenset[str] = frozenset(CURRENCY_EXPONENT)

#: Upper bound for a single monetary amount (fits comfortably in NUMERIC(20,4)).
MAX_AMOUNT = Decimal("1000000000.00")
ZERO = Decimal("0")


class MoneyError(ValueError):
    """Raised for any invalid monetary value. / Geçersiz parasal değer hatası."""

    def __init__(self, message: str, code: str = "INVALID_AMOUNT") -> None:
        super().__init__(message)
        self.code = code


def validate_currency(currency: str) -> str:
    """Normalise and validate an ISO currency code. / Para birimi kodunu doğrular."""
    if not isinstance(currency, str):
        raise MoneyError("Currency must be a string", "INVALID_CURRENCY")
    code = currency.strip().upper()
    if code not in SUPPORTED_CURRENCIES:
        raise MoneyError(f"Unsupported currency: {currency!r}", "UNSUPPORTED_CURRENCY")
    return code


def parse_amount(
    value: Any,
    currency: str | None = None,
    *,
    allow_zero: bool = False,
    allow_negative: bool = False,
    max_amount: Decimal | None = MAX_AMOUNT,
) -> Decimal:
    """Parse an untrusted amount into a ``Decimal``.

    Güvenilmeyen tutar girdisini ``Decimal``'e çevirir.

    Accepts ``str``, ``int`` and ``Decimal``. Rejects ``float`` (and ``bool``), NaN/Infinity, values with
    more decimals than the currency allows, and values outside the permitted range.
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise MoneyError("Amounts must be strings or integers, never floats", "FLOAT_NOT_ALLOWED")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or len(text) > 32:
            raise MoneyError("Amount is empty or too long")
        try:
            amount = Decimal(text)
        except InvalidOperation as exc:
            raise MoneyError(f"Invalid amount: {value!r}") from exc
    else:
        raise MoneyError(f"Unsupported amount type: {type(value).__name__}")

    if not amount.is_finite():
        raise MoneyError("Amount must be finite")
    exponent = CURRENCY_EXPONENT[validate_currency(currency)] if currency else 2
    if amount.as_tuple().exponent < -exponent:  # type: ignore[operator]
        # Allow trailing zeros such as "10.5000" but not real extra precision ("10.505").
        if amount != amount.quantize(Decimal(1).scaleb(-exponent)):
            raise MoneyError(f"Amount has more than {exponent} decimal places", "TOO_MANY_DECIMALS")
    if amount < ZERO and not allow_negative:
        raise MoneyError("Amount must not be negative", "NEGATIVE_AMOUNT")
    if amount == ZERO and not allow_zero:
        raise MoneyError("Amount must be greater than zero", "ZERO_AMOUNT")
    if max_amount is not None and abs(amount) > max_amount:
        raise MoneyError("Amount exceeds the maximum allowed value", "AMOUNT_TOO_LARGE")
    return quantize(amount, currency)


def quantize(amount: Decimal, currency: str | None = None) -> Decimal:
    """Quantize to the currency's minor unit using banker's rounding (only used on exact values)."""
    exponent = CURRENCY_EXPONENT[validate_currency(currency)] if currency else 2
    return amount.quantize(Decimal(1).scaleb(-exponent), rounding=ROUND_HALF_EVEN)


def format_amount(amount: Decimal, currency: str | None = None) -> str:
    """Canonical string representation, e.g. ``Decimal('5') -> '5.00'``."""
    if not isinstance(amount, Decimal):
        raise MoneyError("format_amount expects a Decimal")
    return f"{quantize(amount, currency):f}"


def _pydantic_amount(value: Any) -> Decimal:
    return parse_amount(value, allow_zero=True, allow_negative=True)


def _pydantic_balance(value: Any) -> Decimal:
    return parse_amount(value, allow_zero=True, allow_negative=True, max_amount=None)


def _pydantic_positive(value: Any) -> Decimal:
    return parse_amount(value)


#: Pydantic field type for monetary amounts (string on the wire, Decimal in Python, any sign).
MoneyAmount = Annotated[
    Decimal,
    BeforeValidator(_pydantic_amount),
    PlainSerializer(lambda v: format_amount(v), return_type=str, when_used="always"),
]

#: Pydantic field type for balances/aggregates: any sign, no upper bound (still never a float).
#: Bakiyeler için: işaret ve üst sınır yok (yine de asla float değil).
BalanceAmount = Annotated[
    Decimal,
    BeforeValidator(_pydantic_balance),
    PlainSerializer(lambda v: format_amount(v), return_type=str, when_used="always"),
]

#: Pydantic field type for strictly positive monetary amounts.
PositiveAmount = Annotated[
    Decimal,
    BeforeValidator(_pydantic_positive),
    PlainSerializer(lambda v: format_amount(v), return_type=str, when_used="always"),
]

#: Pydantic field type for a supported currency code.
CurrencyCode = Annotated[str, BeforeValidator(validate_currency)]
