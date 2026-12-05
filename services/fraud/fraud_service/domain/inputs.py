"""Evaluation inputs: the payment under review and a behavioural snapshot built from projections.

Değerlendirme girdileri: incelenen ödeme ve projeksiyonlardan oluşturulan davranış özeti.

All windows are relative to the payment's own ``requested_at`` (deterministic, replay-safe).
Tüm zaman pencereleri ödemenin ``requested_at`` zamanına göredir (deterministik, yeniden oynatmaya uygun).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

#: Payment types that move money to a third party (beneficiary rules apply).
#: Üçüncü tarafa para gönderen ödeme tipleri (alıcı kuralları uygulanır).
BENEFICIARY_PAYMENT_TYPES = frozenset({"TRANSFER", "WALLET_TRANSFER"})


@dataclass(frozen=True)
class PaymentFacts:
    payment_id: uuid.UUID
    payment_type: str
    amount: Decimal
    currency: str
    requested_at: datetime
    customer_id: uuid.UUID | None
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            raise TypeError("amount must be a Decimal")


@dataclass(frozen=True)
class BehaviourSnapshot:
    """What the projections know about the customer *before* this payment. / Ödemeden önceki davranış."""

    history_amounts: tuple[Decimal, ...] = ()  # same currency, not FAILED/CANCELLED, last 90 days
    history_hours: tuple[int, ...] = ()  # UTC hour of each prior payment (any status), last 90 days
    tx_count_1h: int = 0  # prior payments (any status) in the last hour
    tx_count_24h: int = 0
    tx_count_window: int = 0  # prior payments within the velocity window
    today_count: int = 0  # prior payments on the same UTC date
    avg_daily_count: float | None = None  # average per active day over the last 30 days (excl. today)
    failed_24h: int = 0
    account_age_days: float | None = None  # source account
    customer_age_days: float | None = None
    destination_age_days: float | None = None
    destination_owner_id: uuid.UUID | None = None
    is_known_beneficiary: bool = False
    extra: dict[str, object] = field(default_factory=dict)


def is_new_beneficiary(payment: PaymentFacts, behaviour: BehaviourSnapshot) -> bool:
    """First transfer from this source to a third-party destination. / Bu alıcıya ilk transfer mi?"""
    if payment.payment_type not in BENEFICIARY_PAYMENT_TYPES:
        return False
    if payment.source_account_id is None or payment.destination_account_id is None:
        return False
    if behaviour.destination_owner_id is not None and behaviour.destination_owner_id == payment.customer_id:
        return False  # transfer between the customer's own accounts / müşterinin kendi hesapları arası
    return not behaviour.is_known_beneficiary
