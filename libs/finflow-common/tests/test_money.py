from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finflow_common.money import MoneyError, format_amount, parse_amount, validate_currency


@pytest.mark.parametrize("raw,expected", [("10", "10.00"), ("10.5", "10.50"), ("0.01", "0.01"), (7, "7.00"),
                                          (Decimal("3.10"), "3.10"), ("10.5000", "10.50")])
def test_parse_valid(raw, expected):
    assert format_amount(parse_amount(raw, "USD")) == expected


@pytest.mark.parametrize("raw,code", [(1.5, "FLOAT_NOT_ALLOWED"), (True, "FLOAT_NOT_ALLOWED"), ("abc", "INVALID_AMOUNT"),
                                      ("10.001", "TOO_MANY_DECIMALS"), ("-1", "NEGATIVE_AMOUNT"),
                                      ("0", "ZERO_AMOUNT"), ("NaN", "INVALID_AMOUNT"), ("Infinity", "INVALID_AMOUNT"),
                                      ("1000000000.01", "AMOUNT_TOO_LARGE"), ("", "INVALID_AMOUNT")])
def test_parse_invalid(raw, code):
    with pytest.raises(MoneyError) as exc:
        parse_amount(raw, "USD")
    assert exc.value.code == code


def test_currency_validation():
    assert validate_currency(" usd ") == "USD"
    with pytest.raises(MoneyError):
        validate_currency("XYZ")


@given(st.integers(min_value=1, max_value=100_000_000_000))
def test_minor_units_roundtrip(minor):
    """Any amount expressed in cents survives parse/format exactly. / Kuruş cinsinden her tutar korunur."""
    text = f"{minor // 100}.{minor % 100:02d}"
    assert format_amount(parse_amount(text, "EUR")) == text


@given(st.lists(st.integers(min_value=1, max_value=10_000_000), min_size=1, max_size=50))
def test_decimal_sums_are_exact(cents):
    total = sum((parse_amount(f"{c // 100}.{c % 100:02d}") for c in cents), Decimal("0"))
    assert total == Decimal(sum(cents)) / 100


def test_balance_amount_has_no_upper_bound_but_rejects_floats():
    from pydantic import BaseModel, ValidationError

    from finflow_common.money import BalanceAmount

    class M(BaseModel):
        b: BalanceAmount

    assert M(b="123456789012.34").model_dump(mode="json") == {"b": "123456789012.34"}
    assert M(b="-5").model_dump(mode="json") == {"b": "-5.00"}
    with pytest.raises(ValidationError):
        M(b=1.5)
