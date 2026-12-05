"""Bilingual template rendering (pure). / İki dilli şablon işleme (saf)."""

from decimal import Decimal

import pytest

from notification_service.domain.templates import (
    TEMPLATES,
    UnknownTemplateError,
    format_money_param,
    is_known_template,
    render,
)

ALL_TEMPLATES = ["PAYMENT_COMPLETED", "PAYMENT_RECEIVED", "PAYMENT_FAILED", "PAYMENT_REVERSED", "FRAUD_REVIEW"]


def test_catalog_contains_all_contract_templates():
    assert set(ALL_TEMPLATES) == set(TEMPLATES)


@pytest.mark.parametrize("name", ALL_TEMPLATES)
def test_every_template_renders_en_and_tr_with_amount(name):
    r = render(name, {"amount": "1234.5", "currency": "USD", "reason": "Insufficient funds"})
    assert r.template == name
    assert r.subject and r.subject_tr and r.subject != r.subject_tr
    assert "1234.50 USD" in r.body
    assert "1234.50 USD tutarındaki" in r.body_tr
    assert "Educational simulation" in r.body and "Eğitim amaçlı simülasyon" in r.body_tr


@pytest.mark.parametrize("name", ALL_TEMPLATES)
def test_every_template_renders_without_params(name):
    r = render(name, {})
    assert "{" not in r.body and "{" not in r.body_tr
    assert "None" not in r.body and "None" not in r.body_tr
    assert r.body[0].isupper() and r.body_tr[0].isupper()


def test_completed_texts():
    r = render("PAYMENT_COMPLETED", {"amount": "200.00", "currency": "EUR"})
    assert r.subject == "Payment completed" and r.subject_tr == "Ödeme tamamlandı"
    assert r.body.startswith("Your payment of 200.00 EUR was completed successfully.")
    assert r.body_tr.startswith("200.00 EUR tutarındaki ödemeniz başarıyla tamamlandı.")


def test_received_without_amount_is_capitalised_in_turkish():
    r = render("PAYMENT_RECEIVED", {})
    assert r.body.startswith("You received a payment.")
    assert r.body_tr.startswith("Bir ödeme aldınız.")


def test_failed_includes_reason_in_both_languages():
    r = render("PAYMENT_FAILED", {"amount": 50, "currency": "TRY", "reason": "  Insufficient   funds. "})
    assert "50.00 TRY" in r.body
    assert "Reason: Insufficient funds." in r.body
    assert "Sebep: Insufficient funds." in r.body_tr


def test_reversed_and_fraud_review_texts():
    rev = render("PAYMENT_REVERSED", {"amount": "10", "currency": "GBP", "reason": "Operator request"})
    assert "reversed" in rev.body and "ters çevrildi" in rev.body_tr and "Operator request" in rev.body_tr
    fr = render("FRAUD_REVIEW", {"amount": "9000.00", "currency": "USD"})
    assert "reviewed by a fraud analyst" in fr.body
    assert "dolandırıcılık analisti" in fr.body_tr


def test_reason_missing_omits_sentence():
    r = render("PAYMENT_FAILED", {"amount": "1.00", "currency": "USD"})
    assert "Reason" not in r.body and "Sebep" not in r.body_tr


def test_template_name_is_case_insensitive():
    assert render(" payment_completed ", {}).template == "PAYMENT_COMPLETED"
    assert is_known_template("fraud_review") and not is_known_template("NOPE")


def test_unknown_template_raises():
    with pytest.raises(UnknownTemplateError):
        render("WELCOME", {})


def test_money_param_never_accepts_floats_and_handles_garbage():
    assert format_money_param({"amount": 12.5, "currency": "USD"}) is None
    assert format_money_param({"amount": "abc", "currency": "USD"}) is None
    assert format_money_param({"amount": "1.234", "currency": "USD"}) is None  # too many decimals
    assert format_money_param({}) is None
    assert format_money_param({"amount": Decimal("7"), "currency": "usd"}) == "7.00 USD"
    assert format_money_param({"amount": "7.1"}) == "7.10"
    assert format_money_param({"amount": "7.1", "currency": "XXX"}) == "7.10"  # invalid currency dropped


def test_long_reason_is_truncated():
    r = render("PAYMENT_FAILED", {"reason": "x" * 2000})
    assert len(r.body) < 800
