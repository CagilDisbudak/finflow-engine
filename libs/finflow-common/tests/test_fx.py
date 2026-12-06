"""FX math: cross rates, spread, rounding, revaluation. / Döviz hesapları: çapraz kur, marj, yuvarlama, değerleme."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finflow_common import fx

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
RATES = fx.validate_rates(fx.DEFAULT_MID_RATES)


def test_cross_rates_and_client_rate():
    assert fx.cross_mid_rate(RATES, "USD", "EUR") == Decimal("0.92000000")
    assert fx.cross_mid_rate(RATES, "EUR", "TRY") == Decimal("37.50000000")
    assert fx.client_rate(Decimal("0.92000000"), 50) == Decimal("0.91540000")


def test_quote_usd_to_eur_pays_spread_to_the_bank():
    q = fx.make_quote(RATES, Decimal("100.00"), "USD", "EUR", now=NOW)
    assert (q.rate, q.destination_amount, q.mid_destination_amount) == (
        Decimal("0.91540000"), Decimal("91.54"), Decimal("92.00"))
    assert q.revenue == Decimal("0.46") and q.expires_at > NOW


def test_rounding_is_down_to_minor_unit():
    q = fx.make_quote(RATES, Decimal("0.03"), "EUR", "USD", now=NOW)
    # 0.03 EUR × (1/0.92 × 0.995) = 0.032445… USD → 0.03 (never rounded up in the customer's favour)
    assert q.destination_amount == Decimal("0.03")


@pytest.mark.parametrize("code, rates", [
    ("FX_SAME_CURRENCY", None),
    ("FX_AMOUNT_TOO_SMALL", None),
])
def test_quote_rejections(code, rates):
    with pytest.raises(fx.FxError) as err:
        if code == "FX_SAME_CURRENCY":
            fx.make_quote(RATES, Decimal("10"), "USD", "USD", now=NOW)
        else:
            fx.make_quote(RATES, Decimal("0.01"), "TRY", "GBP", now=NOW)  # 0.01 TRY ≈ 0.0002 GBP
    assert err.value.code == code


def test_rate_table_validation():
    with pytest.raises(fx.FxError):
        fx.validate_rates({**RATES, "USD": Decimal("1.1")})
    with pytest.raises(fx.FxError):
        fx.validate_rates({k: v for k, v in RATES.items() if k != "TRY"})
    with pytest.raises(fx.FxError):
        fx.validate_rates({**RATES, "EUR": Decimal("0")})


def test_base_value_for_revaluation():
    assert fx.base_value(Decimal("920.00"), "EUR", RATES) == Decimal("1000.00")
    assert fx.base_value(Decimal("-345.00"), "TRY", RATES) == Decimal("-10.00")


@given(st.decimals(min_value="0.05", max_value="1000000", places=2), st.sampled_from(sorted(RATES)),
       st.sampled_from(sorted(RATES)), st.integers(min_value=0, max_value=300))
def test_customer_never_gets_more_than_the_mid_value(amount, src, dst, spread):
    if src == dst:
        return
    try:
        q = fx.make_quote(RATES, amount, src, dst, spread_bps=spread, now=NOW)
    except fx.FxError as exc:
        assert exc.code == "FX_AMOUNT_TOO_SMALL"
        return
    assert 0 < q.destination_amount <= q.mid_destination_amount
    assert q.revenue >= 0
