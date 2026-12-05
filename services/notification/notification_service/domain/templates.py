"""Bilingual (EN + TR) notification templates – pure rendering, no I/O.

İki dilli (EN + TR) bildirim şablonları – saf işleme, G/Ç yok.

Parameters / Parametreler: ``amount`` (string/int/Decimal, never float), ``currency``, ``reason``.
Amounts are parsed with :func:`finflow_common.money.parse_amount` and rendered with ``format_amount``
(``Decimal`` only). Missing or invalid parameters are omitted gracefully instead of failing.
Tutarlar yalnızca ``Decimal`` ile işlenir; eksik veya geçersiz parametreler hata yerine atlanır.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from finflow_common.money import MoneyError, format_amount, parse_amount, validate_currency

MAX_REASON_LENGTH = 500


class UnknownTemplateError(ValueError):
    """The requested template does not exist (permanent error). / İstenen şablon yok (kalıcı hata)."""


@dataclass(frozen=True)
class Template:
    subject: str
    subject_tr: str
    body: str
    body_tr: str


@dataclass(frozen=True)
class RenderedNotification:
    template: str
    subject: str
    body: str
    subject_tr: str
    body_tr: str


_SIMULATION_EN = "(Educational simulation – no real money.)"
_SIMULATION_TR = "(Eğitim amaçlı simülasyon – gerçek para yoktur.)"

# Placeholders / Yer tutucular: {amount_en} = " of 1234.50 USD", {amount_tr} = "1234.50 USD tutarındaki ",
# {reason_en} = " Reason: …", {reason_tr} = " Sebep: …" – each empty when the parameter is missing.
TEMPLATES: dict[str, Template] = {
    "PAYMENT_COMPLETED": Template(
        subject="Payment completed",
        subject_tr="Ödeme tamamlandı",
        body="Your payment{amount_en} was completed successfully. " + _SIMULATION_EN,
        body_tr="{amount_tr}ödemeniz başarıyla tamamlandı. " + _SIMULATION_TR,
    ),
    "PAYMENT_RECEIVED": Template(
        subject="Payment received",
        subject_tr="Ödeme alındı",
        body="You received a payment{amount_en}. " + _SIMULATION_EN,
        body_tr="{amount_tr}bir ödeme aldınız. " + _SIMULATION_TR,
    ),
    "PAYMENT_FAILED": Template(
        subject="Payment failed",
        subject_tr="Ödeme başarısız",
        body="Your payment{amount_en} could not be completed.{reason_en} Any reserved funds have been released. "
        + _SIMULATION_EN,
        body_tr="{amount_tr}ödemeniz tamamlanamadı.{reason_tr} Rezerve edilen tutar varsa serbest bırakıldı. "
        + _SIMULATION_TR,
    ),
    "PAYMENT_REVERSED": Template(
        subject="Payment reversed",
        subject_tr="Ödeme ters çevrildi",
        body="Your payment{amount_en} was reversed with compensating ledger entries.{reason_en} " + _SIMULATION_EN,
        body_tr="{amount_tr}ödemeniz telafi edici defter kayıtlarıyla ters çevrildi.{reason_tr} " + _SIMULATION_TR,
    ),
    "FRAUD_REVIEW": Template(
        subject="Payment under review",
        subject_tr="Ödeme incelemede",
        body="Your payment{amount_en} is being reviewed by a fraud analyst. "
        "You will be notified once a decision is made. " + _SIMULATION_EN,
        body_tr="{amount_tr}ödemeniz bir dolandırıcılık analisti tarafından inceleniyor. "
        "Karar verildiğinde bilgilendirileceksiniz. " + _SIMULATION_TR,
    ),
}


def normalize_template(name: str) -> str:
    return (name or "").strip().upper()


def is_known_template(name: str) -> bool:
    return normalize_template(name) in TEMPLATES


def format_money_param(params: Mapping[str, Any]) -> str | None:
    """``"1234.50 USD"`` from params, or ``None`` when absent/invalid. / Parametrelerden tutar metni."""
    raw_amount = params.get("amount")
    if raw_amount is None:
        return None
    currency: str | None
    try:
        currency = validate_currency(str(params["currency"])) if params.get("currency") else None
    except MoneyError:
        currency = None
    try:
        amount = parse_amount(raw_amount, currency, allow_zero=True)
    except MoneyError:
        return None  # floats and garbage are never rendered / float ve geçersiz değerler gösterilmez
    text = format_amount(amount, currency)
    return f"{text} {currency}" if currency else text


def _reason(params: Mapping[str, Any]) -> str | None:
    value = params.get("reason")
    if value is None:
        return None
    text = " ".join(str(value).split())[:MAX_REASON_LENGTH].rstrip(". ")
    return text or None


def _capitalize_first(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def render(template: str, params: Mapping[str, Any] | None = None) -> RenderedNotification:
    """Render a template in English and Turkish. / Şablonu İngilizce ve Türkçe işler.

    Raises :class:`UnknownTemplateError` for unknown template names.
    """
    key = normalize_template(template)
    spec = TEMPLATES.get(key)
    if spec is None:
        raise UnknownTemplateError(f"Unknown notification template: {template!r}")
    params = params or {}
    money = format_money_param(params)
    reason = _reason(params)
    values = {
        "amount_en": f" of {money}" if money else "",
        "amount_tr": f"{money} tutarındaki " if money else "",
        "reason_en": f" Reason: {reason}." if reason else "",
        "reason_tr": f" Sebep: {reason}." if reason else "",
    }
    return RenderedNotification(
        template=key,
        subject=spec.subject,
        body=_capitalize_first(spec.body.format(**values)),
        subject_tr=spec.subject_tr,
        body_tr=_capitalize_first(spec.body_tr.format(**values)),
    )
