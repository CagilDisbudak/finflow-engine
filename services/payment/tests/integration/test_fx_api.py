"""Cross-currency transfers: rate book, single-use quotes, FX fields on payments and events.

Dövizli transferler: kur defteri, tek kullanımlık teklifler, ödeme ve olaylardaki FX alanları.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import update

from finflow_common.events.schemas import PaymentRequested
from payment_service.db import SessionLocal
from payment_service.models import FxQuote
from tests.conftest import INTERNAL_TOKEN
from tests.integration.support import headers, load_payment, new_key, outbox_events, seed_account

QUOTES = "/api/v1/payments/fx/quotes"
TRANSFERS = "/api/v1/payments/transfers"


def quote(client: TestClient, customer_id, src="USD", dst="EUR", amount="100.00"):
    resp = client.post(QUOTES, json={"source_currency": src, "destination_currency": dst, "amount": amount},
                       headers=headers(customer_id))
    assert resp.status_code == 201, resp.text
    return resp.json()


def fx_transfer(client: TestClient, src, dst, quote_id, amount="100.00", **extra):
    payload = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
               "amount": amount, "currency": src.currency, "fx_quote_id": quote_id, **extra}
    return client.post(TRANSFERS, json=payload, headers=headers(src.customer_id, key=new_key()))


def test_rates_are_readable_by_any_user_and_internal(client: TestClient) -> None:
    resp = client.get("/api/v1/payments/fx/rates", headers=headers(seed_account().customer_id))
    assert resp.status_code == 200
    body = resp.json()
    assert body["rates"] == {"EUR": "0.92000000", "GBP": "0.79000000", "TRY": "34.50000000", "USD": "1.00000000"}
    assert body["base_currency"] == "USD" and body["spread_bps"] == 50
    internal = client.get("/internal/v1/fx/rates", headers={"X-Internal-Token": INTERNAL_TOKEN})
    assert internal.status_code == 200 and internal.json()["rates"]["TRY"] == "34.50000000"
    assert client.get("/internal/v1/fx/rates").status_code == 403


def test_quote_prices_with_spread(client: TestClient) -> None:
    q = quote(client, seed_account().customer_id)
    assert (q["rate"], q["mid_rate"], q["destination_amount"], q["fx_revenue"]) == (
        "0.91540000", "0.92000000", "91.54", "0.46")


def test_fx_transfer_records_fx_fields_and_event(client: TestClient) -> None:
    src, dst = seed_account(), seed_account(currency="EUR")
    q = quote(client, src.customer_id)
    resp = fx_transfer(client, src, dst, q["id"])
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert (data["currency"], data["destination_currency"], data["destination_amount"]) == ("USD", "EUR", "91.54")
    assert data["fx_rate"] == "0.91540000" and data["fx_quote_id"] == q["id"]
    payment = load_payment(data["id"])
    assert payment.is_fx and payment.fx_mid_rate is not None
    [requested] = outbox_events("payment.requested")
    event = PaymentRequested.model_validate(requested.payload)
    assert (event.destination_amount, event.destination_currency, str(event.fx_rate)) == (
        payment.destination_amount, "EUR", "0.91540000")
    [audit] = [e for e in outbox_events("audit.recorded") if e.payload["action"] == "payment.transfer.create"]
    assert audit.payload["details"]["fx_quote_id"] == q["id"]


def test_quote_is_single_use(client: TestClient) -> None:
    src, dst = seed_account(), seed_account(currency="EUR")
    q = quote(client, src.customer_id)
    assert fx_transfer(client, src, dst, q["id"]).status_code == 202
    again = fx_transfer(client, src, dst, q["id"])
    assert again.status_code == 422 and again.json()["error"]["code"] == "FX_QUOTE_INVALID"


def test_expired_quote_rejected(client: TestClient) -> None:
    src, dst = seed_account(), seed_account(currency="EUR")
    q = quote(client, src.customer_id)
    with SessionLocal() as s, s.begin():
        s.execute(update(FxQuote).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    resp = fx_transfer(client, src, dst, q["id"])
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "FX_QUOTE_EXPIRED"


def test_quote_must_match_amount_currencies_and_owner(client: TestClient) -> None:
    src, dst, gbp = seed_account(), seed_account(currency="EUR"), seed_account(currency="GBP")
    q = quote(client, src.customer_id)
    assert fx_transfer(client, src, dst, q["id"], amount="99.00").json()["error"]["code"] == "FX_QUOTE_INVALID"
    assert fx_transfer(client, src, gbp, q["id"]).json()["error"]["code"] == "FX_QUOTE_INVALID"
    stranger = seed_account()
    other = quote(client, stranger.customer_id)
    assert fx_transfer(client, src, dst, other["id"]).json()["error"]["code"] == "FX_QUOTE_INVALID"
    # the failed attempts did not consume the quote / başarısız denemeler teklifi tüketmedi
    assert fx_transfer(client, src, dst, q["id"]).status_code == 202


def test_quote_not_allowed_for_same_currency_or_scheduled(client: TestClient) -> None:
    src, dst_usd, dst_eur = seed_account(), seed_account(), seed_account(currency="EUR")
    q = quote(client, src.customer_id)
    same = fx_transfer(client, src, dst_usd, q["id"])
    assert same.status_code == 400 and same.json()["error"]["code"] == "VALIDATION_ERROR"
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    scheduled = fx_transfer(client, src, dst_eur, q["id"], scheduled_for=later)
    assert scheduled.status_code == 422 and scheduled.json()["error"]["code"] == "BUSINESS_RULE_VIOLATION"


def test_quote_validation_and_roles(client: TestClient) -> None:
    customer = seed_account().customer_id
    same = client.post(QUOTES, json={"source_currency": "USD", "destination_currency": "USD", "amount": "10.00"},
                       headers=headers(customer))
    assert same.status_code == 400
    staff = client.post(QUOTES, json={"source_currency": "USD", "destination_currency": "EUR", "amount": "10.00"},
                        headers=headers(customer, role="OPERATOR"))
    assert staff.status_code == 403
    floaty = client.post(QUOTES, json={"source_currency": "USD", "destination_currency": "EUR", "amount": 10.5},
                         headers=headers(customer))
    assert floaty.status_code == 400


def test_admin_updates_rate_and_new_quotes_use_it(client: TestClient) -> None:
    customer = seed_account().customer_id
    forbidden = client.put("/api/v1/payments/fx/rates/EUR", json={"mid_rate": "0.90"},
                           headers=headers(customer, role="OPERATOR"))
    assert forbidden.status_code == 403
    resp = client.put("/api/v1/payments/fx/rates/EUR", json={"mid_rate": "0.90"},
                      headers=headers(customer, role="ADMIN"))
    assert resp.status_code == 200 and resp.json()["rates"]["EUR"] == "0.90000000"
    assert client.put("/api/v1/payments/fx/rates/USD", json={"mid_rate": "2"},
                      headers=headers(customer, role="ADMIN")).status_code == 400
    [audit] = [e for e in outbox_events("audit.recorded") if e.payload["action"] == "fx.rate.update"]
    assert audit.payload["details"]["new_mid_per_usd"] == "0.90000000"
    assert quote(client, customer)["mid_rate"] == "0.90000000"
