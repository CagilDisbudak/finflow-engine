"""Deterministic fraud rules. Each hit is a ``RuleHit(rule, score, description, description_tr, details)``.

Deterministik dolandırıcılık kuralları. Her eşleşme iki dilli açıklama içeren bir ``RuleHit`` üretir.

Rules / Kurallar:
* ``LARGE_AMOUNT`` – absolute threshold and/or multiple of the customer's average.
  / Mutlak eşik ve/veya müşteri ortalamasının katı.
* ``VELOCITY`` – too many payments in a short window. / Kısa sürede çok fazla ödeme.
* ``NEW_ACCOUNT`` – source account or customer younger than N days. / Yeni hesap veya müşteri.
* ``SPENDING_PATTERN_CHANGE`` – amount z-score vs history. / Geçmişe göre tutarın z-skoru.
* ``REPEATED_FAILURES`` – failed payments in the last 24 h. / Son 24 saatte başarısız ödemeler.
* ``NEW_BENEFICIARY`` – first transfer to a destination (worse if that account is new). / İlk kez alıcı.
* ``UNUSUAL_FREQUENCY`` – unusual hour of day and/or daily count vs history. / Olağandışı saat/sıklık.

Amount comparisons use ``Decimal`` only. / Tutar karşılaştırmaları yalnızca ``Decimal`` ile yapılır.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from finflow_common import fx
from finflow_common.events.schemas import RuleHit
from finflow_common.money import format_amount
from fraud_service.domain.features import mean_amount
from fraud_service.domain.inputs import BehaviourSnapshot, PaymentFacts, is_new_beneficiary
from fraud_service.domain.thresholds import FraudThresholds

LARGE_AMOUNT = "LARGE_AMOUNT"
VELOCITY = "VELOCITY"
NEW_ACCOUNT = "NEW_ACCOUNT"
SPENDING_PATTERN_CHANGE = "SPENDING_PATTERN_CHANGE"
REPEATED_FAILURES = "REPEATED_FAILURES"
NEW_BENEFICIARY = "NEW_BENEFICIARY"
UNUSUAL_FREQUENCY = "UNUSUAL_FREQUENCY"
SIMULATION_OVERRIDE = "SIMULATION_OVERRIDE"

ALL_RULES = (LARGE_AMOUNT, VELOCITY, NEW_ACCOUNT, SPENDING_PATTERN_CHANGE, REPEATED_FAILURES, NEW_BENEFICIARY,
             UNUSUAL_FREQUENCY)

#: Short labels used in summaries. / Özetlerde kullanılan kısa etiketler.
RULE_LABELS: dict[str, tuple[str, str]] = {
    LARGE_AMOUNT: ("large amount", "yüksek tutar"),
    VELOCITY: ("high payment velocity", "yüksek ödeme hızı"),
    NEW_ACCOUNT: ("new account or customer", "yeni hesap veya müşteri"),
    SPENDING_PATTERN_CHANGE: ("change in spending pattern", "harcama alışkanlığında değişiklik"),
    REPEATED_FAILURES: ("repeated failed payments", "tekrarlanan başarısız ödemeler"),
    NEW_BENEFICIARY: ("new beneficiary", "yeni alıcı"),
    UNUSUAL_FREQUENCY: ("unusual timing or frequency", "olağandışı zaman veya sıklık"),
    SIMULATION_OVERRIDE: ("failure-simulation override", "hata simülasyonu müdahalesi"),
}

Rule = Callable[[PaymentFacts, BehaviourSnapshot, FraudThresholds], RuleHit | None]


def _money(amount: Decimal, currency: str) -> str:
    return format_amount(amount, currency)


def _fmt(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}"


def _fmt_tr(value: float, digits: int = 1) -> str:
    return _fmt(value, digits).replace(".", ",")


def amount_stats(amounts: tuple[Decimal, ...]) -> tuple[int, Decimal | None, Decimal | None]:
    """Count, mean and population standard deviation (Decimal). / Adet, ortalama ve standart sapma."""
    n = len(amounts)
    mean = mean_amount(amounts)
    if mean is None:
        return 0, None, None
    variance = sum(((a - mean) ** 2 for a in amounts), Decimal("0")) / Decimal(n)
    return n, mean, variance.sqrt()


# ------------------------------------------------------------------------------------------ rules
def usd_equivalent(amount: Decimal, currency: str) -> Decimal:
    """USD value at the reference rates – the large-amount threshold is defined in USD (5000 TRY ≠ 5000 USD).

    Referans kurlarla USD karşılığı; büyük tutar eşiği USD cinsindendir."""
    if currency == fx.BASE_CURRENCY:
        return amount
    return fx.base_value(amount, currency, fx.DEFAULT_MID_RATES)


def rule_large_amount(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    usd_value = usd_equivalent(p.amount, p.currency)
    absolute_hit = usd_value >= t.large_amount
    n, mean, _ = amount_stats(b.history_amounts)
    ratio: Decimal | None = None
    ratio_hit = False
    if n >= t.min_history and mean is not None and mean > 0:
        ratio = p.amount / mean
        ratio_hit = ratio >= Decimal(str(t.large_amount_ratio))
    if not (absolute_hit or ratio_hit):
        return None
    amount = _money(p.amount, p.currency)
    en: list[str] = []
    tr: list[str] = []
    if absolute_hit:
        limit = _money(t.large_amount, fx.BASE_CURRENCY)
        if p.currency == fx.BASE_CURRENCY:
            en.append(f"Amount {amount} USD is at or above the large-amount threshold ({limit} USD)")
            tr.append(f"Tutar {amount} USD, büyük tutar eşiğine ({limit} USD) eşit veya üzerinde")
        else:
            usd = _money(usd_value, fx.BASE_CURRENCY)
            en.append(f"Amount {amount} {p.currency} (≈ {usd} USD) is at or above the large-amount threshold "
                      f"({limit} USD)")
            tr.append(f"Tutar {amount} {p.currency} (≈ {usd} USD), büyük tutar eşiğine ({limit} USD) eşit veya "
                      f"üzerinde")
    if ratio_hit and ratio is not None and mean is not None:
        avg = _money(mean, p.currency)
        en.append(f"Amount is {_fmt(float(ratio))}x the customer's average ({avg} {p.currency})")
        tr.append(f"Tutar, müşterinin ortalamasının ({avg} {p.currency}) {_fmt_tr(float(ratio))} katı")
    score = 40 if absolute_hit and ratio_hit else (30 if absolute_hit else 25)
    return RuleHit(
        rule=LARGE_AMOUNT, score=score, description="; ".join(en), description_tr="; ".join(tr),
        details={
            "amount": amount, "currency": p.currency, "usd_equivalent": _money(usd_value, fx.BASE_CURRENCY),
            "threshold": _money(t.large_amount, fx.BASE_CURRENCY), "threshold_currency": fx.BASE_CURRENCY,
            "absolute_hit": absolute_hit, "ratio_hit": ratio_hit,
            "ratio_to_average": round(float(ratio), 2) if ratio is not None else None,
            "customer_average": _money(mean, p.currency) if mean is not None else None, "history_count": n,
        },
    )


def rule_velocity(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    count = b.tx_count_window + 1  # including this payment / bu ödeme dahil
    if count <= t.velocity_max_count:
        return None
    score = min(35, 25 + 5 * (count - t.velocity_max_count - 1))
    w = t.velocity_window_minutes
    return RuleHit(
        rule=VELOCITY, score=score,
        description=f"{count} payments within {w} minutes (limit {t.velocity_max_count})",
        description_tr=f"{w} dakika içinde {count} ödeme (sınır {t.velocity_max_count})",
        details={"count": count, "window_minutes": w, "max_count": t.velocity_max_count},
    )


def rule_new_account(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    limit = t.new_account_days
    en: list[str] = []
    tr: list[str] = []
    young: list[float] = []
    if b.account_age_days is not None and b.account_age_days < limit:
        young.append(b.account_age_days)
        en.append(f"Source account is {_fmt(b.account_age_days)} days old (threshold {limit} days)")
        tr.append(f"Kaynak hesap {_fmt_tr(b.account_age_days)} günlük (eşik {limit} gün)")
    if b.customer_age_days is not None and b.customer_age_days < limit:
        young.append(b.customer_age_days)
        en.append(f"Customer registered {_fmt(b.customer_age_days)} days ago (threshold {limit} days)")
        tr.append(f"Müşteri {_fmt_tr(b.customer_age_days)} gün önce kayıt oldu (eşik {limit} gün)")
    if not young:
        return None
    score = 20 if len(young) == 2 else 15
    if min(young) < 1.0:
        score += 5
    return RuleHit(
        rule=NEW_ACCOUNT, score=min(score, 25), description="; ".join(en), description_tr="; ".join(tr),
        details={
            "account_age_days": round(b.account_age_days, 2) if b.account_age_days is not None else None,
            "customer_age_days": round(b.customer_age_days, 2) if b.customer_age_days is not None else None,
            "threshold_days": limit,
        },
    )


def rule_spending_pattern_change(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    n, mean, std = amount_stats(b.history_amounts)
    if n < t.min_history or mean is None or std is None:
        return None
    # Constant history → use 10 % of the mean (at least 1.00) as the spread. / Sabit geçmiş için yedek sapma.
    effective_std = std if std > 0 else max(mean * Decimal("0.1"), Decimal("1"))
    z = (p.amount - mean) / effective_std
    if z < Decimal(str(t.zscore_threshold)):
        return None
    zf = float(z)
    score = 25 if zf >= 2 * t.zscore_threshold else 20
    return RuleHit(
        rule=SPENDING_PATTERN_CHANGE, score=score,
        description=f"Amount deviates {_fmt(zf)} standard deviations from the customer's usual spending",
        description_tr=f"Tutar, müşterinin olağan harcamasından {_fmt_tr(zf)} standart sapma uzakta",
        details={"z_score": round(zf, 2), "threshold": t.zscore_threshold, "history_count": n,
                 "mean": _money(mean, p.currency), "std": _money(std, p.currency)},
    )


def rule_repeated_failures(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    if b.failed_24h < t.failed_attempts_threshold:
        return None
    score = min(30, 20 + 5 * (b.failed_24h - t.failed_attempts_threshold))
    return RuleHit(
        rule=REPEATED_FAILURES, score=score,
        description=f"{b.failed_24h} failed payments in the last 24 hours (threshold {t.failed_attempts_threshold})",
        description_tr=f"Son 24 saatte {b.failed_24h} başarısız ödeme (eşik {t.failed_attempts_threshold})",
        details={"failed_24h": b.failed_24h, "threshold": t.failed_attempts_threshold},
    )


def rule_new_beneficiary(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    if not is_new_beneficiary(p, b):
        return None
    new_destination = b.destination_age_days is not None and b.destination_age_days < t.new_account_days
    if new_destination:
        age = b.destination_age_days or 0.0
        en = f"First transfer to this beneficiary, whose account is only {_fmt(age)} days old"
        tr = f"Bu alıcıya ilk transfer; alıcı hesabı yalnızca {_fmt_tr(age)} günlük"
    else:
        en = "First transfer to this beneficiary"
        tr = "Bu alıcıya ilk transfer"
    return RuleHit(
        rule=NEW_BENEFICIARY, score=20 if new_destination else 10, description=en, description_tr=tr,
        details={"destination_account_new": new_destination,
                 "destination_age_days": round(b.destination_age_days, 2)
                 if b.destination_age_days is not None else None},
    )


def _circular_hour_distance(a: int, b: int) -> int:
    d = abs(a - b) % 24
    return min(d, 24 - d)


def rule_unusual_frequency(p: PaymentFacts, b: BehaviourSnapshot, t: FraudThresholds) -> RuleHit | None:
    hour = p.requested_at.hour
    en: list[str] = []
    tr: list[str] = []
    hour_hit = False
    if len(b.history_hours) >= t.unusual_hour_min_history:
        nearby = sum(1 for h in b.history_hours if _circular_hour_distance(h, hour) <= 1)
        if nearby == 0:
            hour_hit = True
            en.append(f"Payment at {hour:02d}:00 UTC, an hour this customer has not used before "
                      f"({len(b.history_hours)} earlier payments)")
            tr.append(f"Ödeme saati {hour:02d}:00 UTC; müşteri bu saatte daha önce ödeme yapmadı "
                      f"({len(b.history_hours)} önceki ödeme)")
    daily_hit = False
    today = b.today_count + 1
    if b.avg_daily_count is not None and b.avg_daily_count > 0:
        limit = t.unusual_daily_multiplier * b.avg_daily_count
        if today >= 3 and today > limit:
            daily_hit = True
            en.append(f"{today} payments today vs. an average of {_fmt(b.avg_daily_count)} per active day")
            tr.append(f"Bugün {today} ödeme; aktif gün başına ortalama {_fmt_tr(b.avg_daily_count)}")
    if not (hour_hit or daily_hit):
        return None
    score = 20 if hour_hit and daily_hit else (15 if daily_hit else 10)
    return RuleHit(
        rule=UNUSUAL_FREQUENCY, score=score, description="; ".join(en), description_tr="; ".join(tr),
        details={"hour_utc": hour, "unusual_hour": hour_hit, "unusual_daily_count": daily_hit,
                 "today_count": today, "avg_daily_count": round(b.avg_daily_count, 2)
                 if b.avg_daily_count is not None else None},
    )


RULES: tuple[Rule, ...] = (
    rule_large_amount,
    rule_velocity,
    rule_new_account,
    rule_spending_pattern_change,
    rule_repeated_failures,
    rule_new_beneficiary,
    rule_unusual_frequency,
)


def evaluate_rules(payment: PaymentFacts, behaviour: BehaviourSnapshot, thresholds: FraudThresholds) -> list[RuleHit]:
    """Run every rule; return the hits in rule order. / Tüm kuralları çalıştırır."""
    hits: list[RuleHit] = []
    for rule in RULES:
        hit = rule(payment, behaviour, thresholds)
        if hit is not None:
            hits.append(hit)
    return hits


def simulation_override_hit(forced: str, original: dict[str, object]) -> RuleHit:
    """Marker hit recorded when the failure simulation forces a decision. / Simülasyon müdahalesi kaydı."""
    return RuleHit(
        rule=SIMULATION_OVERRIDE, score=0,
        description=f"Decision forced to {forced} by the failure simulation (demo only)",
        description_tr=f"Karar, hata simülasyonu tarafından {forced} olarak zorlandı (yalnızca demo)",
        details={"forced_decision": forced, **original},
    )
