"""Loading and scoring the anomaly model. / Anomali modelinin yüklenmesi ve skorlanması.

The raw Isolation Forest score ``s = -score_samples(x)`` (≈0.35 normal … ≈0.8 anomalous) is normalised
to 0..1 with a calibration stored in the artifact: ``norm = clip((s − p50) / (p99.5 − p50), 0, 1)`` where
p50 / p99.5 are percentiles of the training scores. A typical payment therefore contributes ~0 points
and only clearly unusual behaviour approaches 1.
Ham skor eğitim skorlarının yüzdelikleriyle 0..1 aralığına normalize edilir.

The model is an **educational** artifact trained on synthetic data – never a production detector.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from finflow_common.logging import get_logger
from fraud_service.domain.features import FEATURE_NAMES, as_vector

log = get_logger(__name__)

RULES_ONLY_VERSION = "rules-only"


def normalise(raw: np.ndarray | float, lo: float, hi: float) -> np.ndarray | float:
    """Map raw anomaly scores to 0..1 using the stored calibration. / Ham skoru 0..1 aralığına taşır."""
    span = max(hi - lo, 1e-9)
    return np.clip((np.asarray(raw, dtype=float) - lo) / span, 0.0, 1.0)


@dataclass
class AnomalyModel:
    version: str
    estimator: Any
    calibration: dict[str, float]
    metadata: dict[str, Any] = field(default_factory=dict)
    feature_names: tuple[str, ...] = FEATURE_NAMES

    def raw_scores(self, x: np.ndarray) -> np.ndarray:
        return -self.estimator.score_samples(np.asarray(x, dtype=float))

    def score_batch(self, x: np.ndarray) -> np.ndarray:
        """Normalised 0..1 anomaly scores. / Normalize edilmiş 0..1 anomali skorları."""
        return np.asarray(normalise(self.raw_scores(x), self.calibration["lo"], self.calibration["hi"]))

    def score(self, features: dict[str, float]) -> float:
        vector = np.asarray([as_vector(features)], dtype=float)
        return round(float(self.score_batch(vector)[0]), 4)

    @property
    def trained_at(self) -> str | None:
        value = self.metadata.get("trained_at")
        return str(value) if value else None


def artifact_paths(directory: str | Path, version: str) -> tuple[Path, Path]:
    base = Path(directory)
    return base / f"{version}.joblib", base / f"{version}.json"


def load_model(directory: str | Path, version: str) -> AnomalyModel | None:
    """Load ``<version>.joblib`` + metadata; ``None`` when missing (service falls back to rules only).

    Model dosyası yoksa ``None`` döner (servis yalnızca kurallarla çalışır).
    """
    model_path, meta_path = artifact_paths(directory, version)
    if not model_path.exists():
        log.warning("fraud_model_missing", path=str(model_path))
        return None
    bundle = joblib.load(model_path)  # our own build artifact / kendi build çıktımız
    names = tuple(bundle.get("feature_names", ()))
    if names != FEATURE_NAMES:
        raise ValueError(f"Model feature list {names} does not match {FEATURE_NAMES}")
    metadata: dict[str, Any] = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    return AnomalyModel(version=str(bundle.get("version", version)), estimator=bundle["estimator"],
                        calibration=dict(bundle["calibration"]), metadata=metadata)


@lru_cache(maxsize=1)
def get_default_model() -> AnomalyModel | None:
    """Process-wide model from settings (cached). / Ayarlardaki model (önbellekli)."""
    from fraud_service.config import get_settings

    settings = get_settings()
    return load_model(settings.fraud_model_dir, settings.fraud_model_version)
