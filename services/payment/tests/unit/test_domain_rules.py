"""Unit tests for idempotency primitives, business rules and request schemas (no I/O).

Idempotency temel öğeleri, iş kuralları ve istek şemaları için birim testleri (G/Ç yok).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from finflow_common.events.schemas import AccountType, PaymentStatus, PaymentType, Role
from payment_service.api.schemas import AccountMoneyRequest, RefundRequest, ReverseRequest, TransferRequest
from payment_service.domain import rules
from payment_service.domain.idempotency import (
    InvalidIdempotencyKey,
    canonical_json,
    request_fingerprint,
    validate_idempotency_key,
)

# ------------------------------------------------------------------ Idempotency-Key format


@pytest.mark.parametrize("key", ["abcdefgh", "A" * 128, "order-123_456:789.x", "8f0e1a1e-0000-4000-8000-000000000000"])
def test_valid_keys(key: str) -> None:
    assert validate_idempotency_key(key) == key


@pytest.mark.parametrize("key", ["", "short", "a" * 129, "has space1", "bad/slash1", "emoji😀abcd", "semi;colon1"])
def test_invalid_keys(key: str) -> None:
    with pytest.raises(InvalidIdempotencyKey):
        validate_idempotency_key(key)


# ------------------------------------------------------------------ fingerprints


def test_fingerprint_is_sha256_hex_and_stable() -> None:
    body = {"amount": "10.00", "currency": "USD"}
    fp = request_fingerprint("post", "/api/v1/payments/transfers", body)
    assert len(fp) == 64 and all(c in "0123456789abcdef" for c in fp)
    assert fp == request_fingerprint("POST", "/api/v1/payments/transfers", dict(reversed(list(body.items()))))


def test_fingerprint_depends_on_method_route_and_body() -> None:
    base = request_fingerprint("POST", "/a", {"x": "1"})
    assert base != request_fingerprint("PUT", "/a", {"x": "1"})
    assert base != request_fingerprint("POST", "/b", {"x": "1"})
    assert base != request_fingerprint("POST", "/a", {"x": "2"})


@given(st.dictionaries(st.text(min_size=1, max_size=8), st.one_of(st.text(max_size=8), st.integers(), st.none()),
                       max_size=6))
def test_canonical_json_is_key_order_independent(data: dict) -> None:
    shuffled = dict(sorted(data.items(), key=lambda kv: kv[0], reverse=True))
    assert canonical_json(data) == canonical_json(shuffled)
    assert json.loads(canonical_json(data)) == data


# ------------------------------------------------------------------ rules


def test_normalize_account_number() -> None:
    assert rules.normalize_account_number("ff12 3456 7890 1234 56") == "FF1234567890123456"
    for bad in ("short", "FF12-3456-7890", "x" * 40):
        with pytest.raises(ValueError):
            rules.normalize_account_number(bad)


def test_transfer_type_wallet_to_wallet_only() -> None:
    assert rules.transfer_type(AccountType.WALLET, AccountType.WALLET) is PaymentType.WALLET_TRANSFER
    assert rules.transfer_type("WALLET", "CHECKING") is PaymentType.TRANSFER
    assert rules.transfer_type("CHECKING", "WALLET") is PaymentType.TRANSFER
    assert rules.transfer_type("SAVINGS", "CHECKING") is PaymentType.TRANSFER


def test_refund_rules() -> None:
    assert rules.refund_fits(Decimal("100"), Decimal("0"), Decimal("100"))
    assert rules.refund_fits(Decimal("100"), Decimal("60"), Decimal("40"))
    assert not rules.refund_fits(Decimal("100"), Decimal("60"), Decimal("40.01"))
    assert not rules.refund_fits(Decimal("100"), Decimal("0"), Decimal("0"))
    assert rules.remaining_refundable(Decimal("100"), Decimal("30")) == Decimal("70")
    assert rules.remaining_refundable(Decimal("100"), Decimal("130")) == Decimal("0")
    assert {PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER} == rules.REFUNDABLE_TYPES


def test_reversal_rule() -> None:
    assert rules.can_reverse(PaymentStatus.COMPLETED, Decimal("0"))
    assert not rules.can_reverse(PaymentStatus.COMPLETED, Decimal("0.01"))
    assert not rules.can_reverse("PROCESSING", Decimal("0"))


def test_actor_label() -> None:
    uid = uuid.uuid4()
    assert rules.actor_label(Role.CUSTOMER, uid) == f"customer:{uid}"
    assert rules.actor_label("ADMIN", uid) == f"admin:{uid}"


# ------------------------------------------------------------------ request schemas


def _transfer(**overrides: object) -> dict:
    body: dict = {"source_account_id": str(uuid.uuid4()), "destination_account_id": str(uuid.uuid4()),
                  "amount": "200.00", "currency": "usd"}
    body.update(overrides)
    return body


def test_transfer_schema_normalises() -> None:
    req = TransferRequest.model_validate(_transfer(amount="200.5", description="  Rent  "))
    assert req.amount == Decimal("200.50") and req.currency == "USD" and req.description == "Rent"
    dumped = req.model_dump(mode="json")
    assert dumped["amount"] == "200.50"


@pytest.mark.parametrize("amount", [200.5, 200, True, None, "abc", "0", "-1", "1.001", "1000000000.01", "NaN"])
def test_amounts_must_be_valid_json_strings(amount: object) -> None:
    with pytest.raises(ValidationError):
        TransferRequest.model_validate(_transfer(amount=amount))


def test_transfer_requires_exactly_one_destination() -> None:
    with pytest.raises(ValidationError):
        TransferRequest.model_validate(_transfer(destination_account_number="FF1234567890"))
    with pytest.raises(ValidationError):
        TransferRequest.model_validate(_transfer(destination_account_id=None))
    req = TransferRequest.model_validate(_transfer(destination_account_id=None,
                                                   destination_account_number="ff12 3456 7890"))
    assert req.destination_account_number == "FF1234567890"


def test_transfer_rejects_unknown_fields_and_bad_currency() -> None:
    with pytest.raises(ValidationError):
        TransferRequest.model_validate(_transfer(foo="bar"))
    with pytest.raises(ValidationError):
        TransferRequest.model_validate(_transfer(currency="BTC"))


def test_scheduled_for_naive_is_utc() -> None:
    req = TransferRequest.model_validate(_transfer(scheduled_for="2030-01-01T10:00:00"))
    assert req.scheduled_for == datetime(2030, 1, 1, 10, tzinfo=UTC)
    req = TransferRequest.model_validate(_transfer(scheduled_for="2030-01-01T12:00:00+02:00"))
    assert req.scheduled_for == datetime(2030, 1, 1, 10, tzinfo=UTC)


def test_other_request_schemas() -> None:
    assert AccountMoneyRequest.model_validate({"account_id": str(uuid.uuid4()), "amount": "1.00",
                                               "currency": "TRY"}).currency == "TRY"
    assert RefundRequest.model_validate({"amount": "5.00", "reason": ""}).reason is None
    with pytest.raises(ValidationError):
        ReverseRequest.model_validate({"reason": "   "})
    with pytest.raises(ValidationError):
        RefundRequest.model_validate({"amount": 5})
