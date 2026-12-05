"""Pure payment business rules. / Saf ödeme iş kuralları.

No I/O: the application services feed these functions with data loaded inside their transaction.
G/Ç yoktur: uygulama servisleri bu fonksiyonlara işlem içinde yüklenen verileri verir.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal

from finflow_common.events.schemas import AccountType, PaymentStatus, PaymentType, Role
from finflow_common.money import ZERO

_ACCOUNT_NUMBER_RE = re.compile(r"^[A-Z0-9]{8,34}$")

#: Only plain transfers can be refunded (they have a source and a destination account).
#: Yalnızca kaynak ve hedef hesabı olan transferler iade edilebilir.
REFUNDABLE_TYPES: frozenset[PaymentType] = frozenset({PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER})


def normalize_account_number(value: str) -> str:
    """Strip spaces and upper-case (``FF12 3456`` → ``FF123456``); raise ``ValueError`` if malformed.

    Boşlukları kaldırır ve büyük harfe çevirir; hatalıysa ``ValueError`` fırlatır.
    """
    normalized = "".join(value.split()).upper()
    if not _ACCOUNT_NUMBER_RE.fullmatch(normalized):
        raise ValueError("Account number must be 8-34 letters or digits")
    return normalized


def transfer_type(source_type: AccountType | str, destination_type: AccountType | str) -> PaymentType:
    """Wallet → wallet transfers become ``WALLET_TRANSFER``. / Cüzdandan cüzdana transfer ``WALLET_TRANSFER``."""
    if AccountType(source_type) is AccountType.WALLET and AccountType(destination_type) is AccountType.WALLET:
        return PaymentType.WALLET_TRANSFER
    return PaymentType.TRANSFER


def remaining_refundable(original_amount: Decimal, refunded_amount: Decimal) -> Decimal:
    """Amount that can still be refunded (INV-13). / Hâlâ iade edilebilecek tutar (INV-13)."""
    return max(original_amount - refunded_amount, ZERO)


def refund_fits(original_amount: Decimal, refunded_amount: Decimal, requested: Decimal) -> bool:
    """``refunded + requested ≤ original`` – checked under a row lock on the original payment.

    Asıl ödemenin satır kilidi altında kontrol edilir: ``iade edilen + talep ≤ asıl tutar``.
    """
    return requested > ZERO and refunded_amount + requested <= original_amount


def can_reverse(status: PaymentStatus | str, refunded_amount: Decimal) -> bool:
    """A payment can be reversed only when COMPLETED and never (partially) refunded.

    Bir ödeme yalnızca COMPLETED iken ve hiç iade edilmemişse ters çevrilebilir.
    """
    return PaymentStatus(status) is PaymentStatus.COMPLETED and refunded_amount == ZERO


def actor_label(role: Role | str, user_id: uuid.UUID | str) -> str:
    """History actor, e.g. ``customer:<uuid>``. / Geçmiş kaydındaki aktör etiketi."""
    return f"{Role(role).value.lower()}:{user_id}"
