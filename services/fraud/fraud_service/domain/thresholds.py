"""Configurable fraud thresholds (value object). / Yapılandırılabilir dolandırıcılık eşikleri (değer nesnesi).

The persisted copy lives in the single-row ``fraud_settings`` table and is editable via the API.
Kalıcı kopya tek satırlık ``fraud_settings`` tablosundadır ve API ile düzenlenebilir.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class FraudThresholds:
    # Risk level boundaries on the 0..100 score: LOW < medium <= MEDIUM < high <= HIGH < critical <= CRITICAL.
    # 0..100 skoru üzerinde risk seviyesi sınırları.
    medium_threshold: int = 30
    high_threshold: int = 70
    critical_threshold: int = 85
    # LARGE_AMOUNT: absolute amount (Decimal, money) and ratio to the customer's average.
    large_amount: Decimal = Decimal("5000.00")
    large_amount_ratio: float = 5.0
    # VELOCITY: more than ``velocity_max_count`` payments within ``velocity_window_minutes``.
    velocity_window_minutes: int = 10
    velocity_max_count: int = 5
    # NEW_ACCOUNT / NEW_BENEFICIARY: "new" means younger than this many days.
    new_account_days: int = 7
    # SPENDING_PATTERN_CHANGE: z-score of the amount vs the customer's history.
    zscore_threshold: float = 3.0
    # Minimum number of historical payments before history-based rules apply.
    min_history: int = 5
    # REPEATED_FAILURES: failed payments in the last 24 h.
    failed_attempts_threshold: int = 3
    # UNUSUAL_FREQUENCY: today's count vs average daily count; hour-of-day needs this much history.
    unusual_daily_multiplier: float = 3.0
    unusual_hour_min_history: int = 10
    llm_enabled: bool = False

    def __post_init__(self) -> None:
        if not (0 < self.medium_threshold < self.high_threshold < self.critical_threshold <= 100):
            raise ValueError("Thresholds must satisfy 0 < medium < high < critical <= 100")
        if not isinstance(self.large_amount, Decimal):
            raise TypeError("large_amount must be a Decimal (money is never a float)")
        if self.large_amount <= 0:
            raise ValueError("large_amount must be positive")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
