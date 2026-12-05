"""Deterministic synthetic behaviour data (seeded numpy). No real customer data is ever used.

Deterministik sentetik davranış verisi (tohumlu numpy). Hiçbir gerçek müşteri verisi kullanılmaz.

Columns follow :data:`fraud_service.domain.features.FEATURE_NAMES` exactly, so training and production
use the same feature contract. Anomalies are injected from five archetypes, each combining several
signals (as real fraud rarely shows a single symptom). / Anomaliler beş örüntüden üretilir.
"""

from __future__ import annotations

import numpy as np

from fraud_service.domain.features import FEATURE_NAMES, MAX_AGE_DAYS

ANOMALY_TYPES: tuple[str, ...] = ("large_amount", "burst", "new_account_night", "repeated_failures", "mule")


def _hour_features(hours: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    angle = 2.0 * np.pi * (hours % 24.0) / 24.0
    return np.sin(angle), np.cos(angle)


def _assemble(amount: np.ndarray, ratio: np.ndarray, hours: np.ndarray, tx_1h: np.ndarray, tx_24h: np.ndarray,
              age: np.ndarray, new_benef: np.ndarray, failed: np.ndarray) -> np.ndarray:
    hour_sin, hour_cos = _hour_features(hours)
    columns = {
        "log_amount": np.log1p(np.clip(amount, 1.0, 1e9)),
        "amount_to_avg_ratio": np.clip(ratio, 0.0, 1000.0),
        "hour_sin": hour_sin,
        "hour_cos": hour_cos,
        "tx_count_1h": tx_1h.astype(float),
        "tx_count_24h": np.maximum(tx_24h, tx_1h).astype(float),
        "account_age_days": np.clip(age, 0.0, MAX_AGE_DAYS),
        "is_new_beneficiary": new_benef.astype(float),
        "failed_24h": failed.astype(float),
    }
    return np.column_stack([columns[name] for name in FEATURE_NAMES])


def generate_normal(rng: np.random.Generator, n: int) -> np.ndarray:
    """Everyday behaviour: modest amounts close to the customer's average, daytime, few payments per day."""
    amount = rng.lognormal(mean=np.log(120.0), sigma=0.8, size=n)
    ratio = rng.lognormal(mean=0.0, sigma=0.3, size=n)
    daytime = rng.normal(14.0, 3.5, size=n)
    anytime = rng.uniform(0.0, 24.0, size=n)
    hours = np.where(rng.random(n) < 0.05, anytime, daytime) % 24.0
    tx_1h = rng.poisson(0.3, size=n)
    tx_24h = tx_1h + rng.poisson(2.0, size=n)
    age = 30.0 + rng.exponential(500.0, size=n)
    new_benef = rng.random(n) < 0.12
    failed = rng.poisson(0.05, size=n)
    return _assemble(amount, ratio, hours, tx_1h, tx_24h, age, new_benef, failed)


def generate_anomalies(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Injected anomalies; returns ``(X, archetype_index)``. / Enjekte edilen anomaliler."""
    kinds = rng.integers(0, len(ANOMALY_TYPES), size=n)
    base = generate_normal(rng, n)
    rows = []
    for i, kind in enumerate(kinds):
        name = ANOMALY_TYPES[int(kind)]
        amount = float(np.expm1(base[i, 0]))
        ratio, hour = float(base[i, 1]), float(rng.normal(14.0, 3.5) % 24.0)
        tx_1h, tx_24h = int(base[i, 4]), int(base[i, 5])
        age, new_benef, failed = float(base[i, 6]), bool(base[i, 7]), int(base[i, 8])
        if name == "large_amount":
            amount = float(rng.lognormal(np.log(8000.0), 0.5))
            ratio = float(rng.uniform(8.0, 60.0))
            new_benef = bool(rng.random() < 0.5)
        elif name == "burst":
            tx_1h = int(rng.integers(6, 16))
            tx_24h = tx_1h + int(rng.integers(5, 21))
            new_benef = bool(rng.random() < 0.6)
            ratio = float(rng.uniform(1.0, 4.0))
        elif name == "new_account_night":
            age = float(rng.uniform(0.0, 5.0))
            hour = float(rng.uniform(0.0, 5.0))
            ratio = float(rng.uniform(2.0, 10.0))
            new_benef = True
        elif name == "repeated_failures":
            failed = int(rng.integers(3, 10))
            tx_1h = int(rng.integers(2, 7))
            tx_24h = tx_1h + int(rng.integers(2, 10))
        else:  # mule: new beneficiary, large multiple, young account
            new_benef = True
            ratio = float(rng.uniform(5.0, 30.0))
            amount = float(rng.lognormal(np.log(3000.0), 0.6))
            age = float(rng.uniform(0.0, 20.0))
        rows.append(_assemble(np.array([amount]), np.array([ratio]), np.array([hour]), np.array([tx_1h]),
                              np.array([tx_24h]), np.array([age]), np.array([new_benef]), np.array([failed]))[0])
    return np.vstack(rows) if rows else np.empty((0, len(FEATURE_NAMES))), kinds


def make_dataset(seed: int, n_normal: int, n_anomalies: int) -> tuple[np.ndarray, np.ndarray]:
    """Shuffled ``(X, y)`` with ``y = 1`` for injected anomalies. Same seed → identical data."""
    rng = np.random.default_rng(seed)
    normal = generate_normal(rng, n_normal)
    anomalies, _ = generate_anomalies(rng, n_anomalies)
    x = np.vstack([normal, anomalies])
    y = np.concatenate([np.zeros(n_normal, dtype=int), np.ones(n_anomalies, dtype=int)])
    order = rng.permutation(len(y))
    return x[order], y[order]
