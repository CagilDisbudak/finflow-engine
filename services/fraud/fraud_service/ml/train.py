"""Train the educational Isolation Forest: ``python -m fraud_service.ml.train``.

Eğitim amaçlı Isolation Forest modelini eğitir. Deterministic: same seed → same data and same model.
Deterministik: aynı tohum → aynı veri ve aynı model.

Outputs (``fraud_service/ml/artifacts/``): ``iforest-v1.joblib`` (estimator + calibration) and
``iforest-v1.json`` (metadata + evaluation on a held-out synthetic set).
"""

from __future__ import annotations

import argparse
import json
import platform
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score, precision_recall_fscore_support, roc_auc_score

from fraud_service import EDUCATIONAL_DISCLAIMER, EDUCATIONAL_DISCLAIMER_TR
from fraud_service.config import DEFAULT_ARTIFACT_DIR
from fraud_service.domain.features import FEATURE_NAMES
from fraud_service.ml.model import AnomalyModel, artifact_paths
from fraud_service.ml.synthetic import ANOMALY_TYPES, make_dataset

MODEL_VERSION = "iforest-v1"


@dataclass(frozen=True)
class TrainConfig:
    seed: int = 42
    n_normal: int = 8000
    contamination: float = 0.02
    n_estimators: int = 200
    max_samples: int = 256
    eval_normal: int = 2000
    eval_anomalies: int = 100
    flag_threshold: float = 0.5  # normalised score at which a sample counts as "flagged" in the metrics

    @property
    def n_anomalies(self) -> int:
        return max(1, round(self.n_normal * self.contamination / (1 - self.contamination)))


def train_model(config: TrainConfig = TrainConfig()) -> AnomalyModel:
    """Generate data, fit the forest, calibrate the normalisation, evaluate on held-out data."""
    x_train, _ = make_dataset(config.seed, config.n_normal, config.n_anomalies)
    estimator = IsolationForest(
        n_estimators=config.n_estimators,
        max_samples=config.max_samples,
        contamination=config.contamination,
        random_state=config.seed,
    )
    estimator.fit(x_train)
    raw_train = -estimator.score_samples(x_train)
    calibration = {"lo": float(np.percentile(raw_train, 50)), "hi": float(np.percentile(raw_train, 99.5)),
                   "method": "clip((s - p50) / (p99.5 - p50), 0, 1) with s = -score_samples(x)"}
    model = AnomalyModel(version=MODEL_VERSION, estimator=estimator, calibration=calibration)
    model.metadata = {
        "version": MODEL_VERSION,
        "trained_at": datetime.now(UTC).isoformat(),
        "algorithm": "sklearn.ensemble.IsolationForest",
        "feature_names": list(FEATURE_NAMES),
        "contamination": config.contamination,
        "n_estimators": config.n_estimators,
        "max_samples": config.max_samples,
        "seed": config.seed,
        "training_samples": {"normal": config.n_normal, "anomalies": config.n_anomalies},
        "anomaly_archetypes": list(ANOMALY_TYPES),
        "calibration": calibration,
        "evaluation": evaluate(model, config),
        "library_versions": {"scikit-learn": sklearn.__version__, "numpy": np.__version__,
                             "python": platform.python_version()},
        "educational": True,
        "disclaimer": EDUCATIONAL_DISCLAIMER,
        "disclaimer_tr": EDUCATIONAL_DISCLAIMER_TR,
    }
    return model


def evaluate(model: AnomalyModel, config: TrainConfig) -> dict[str, Any]:
    """Metrics on a held-out synthetic set (different seed). / Ayrı tohumlu test kümesinde metrikler."""
    x_eval, y_eval = make_dataset(config.seed + 1, config.eval_normal, config.eval_anomalies)
    scores = model.score_batch(x_eval)
    flagged = (scores >= config.flag_threshold).astype(int)
    precision, recall, f1, _ = precision_recall_fscore_support(y_eval, flagged, average="binary", zero_division=0)
    return {
        "dataset": {"seed": config.seed + 1, "normal": config.eval_normal, "anomalies": config.eval_anomalies},
        "roc_auc": round(float(roc_auc_score(y_eval, scores)), 4),
        "average_precision": round(float(average_precision_score(y_eval, scores)), 4),
        "flag_threshold": config.flag_threshold,
        "precision_at_threshold": round(float(precision), 4),
        "recall_at_threshold": round(float(recall), 4),
        "f1_at_threshold": round(float(f1), 4),
        "mean_score_normal": round(float(scores[y_eval == 0].mean()), 4),
        "mean_score_anomaly": round(float(scores[y_eval == 1].mean()), 4),
        "false_positive_rate": round(float(flagged[y_eval == 0].mean()), 4),
        "note": "Synthetic data only; these numbers say nothing about real-world fraud detection.",
    }


def save_model(model: AnomalyModel, directory: str | Path) -> tuple[Path, Path]:
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    model_path, meta_path = artifact_paths(out, model.version)
    joblib.dump({"version": model.version, "estimator": model.estimator, "calibration": model.calibration,
                 "feature_names": list(FEATURE_NAMES)}, model_path, compress=3)
    meta_path.write_text(json.dumps(model.metadata, indent=2, ensure_ascii=False) + "\n")
    return model_path, meta_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Train the educational FinFlow Isolation Forest")
    parser.add_argument("--output-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--seed", type=int, default=TrainConfig.seed)
    parser.add_argument("--n-normal", type=int, default=TrainConfig.n_normal)
    args = parser.parse_args(argv)
    model = train_model(TrainConfig(seed=args.seed, n_normal=args.n_normal))
    model_path, meta_path = save_model(model, args.output_dir)
    ev = model.metadata["evaluation"]
    print(f"saved {model_path} and {meta_path}")
    print(f"held-out synthetic ROC AUC={ev['roc_auc']} AP={ev['average_precision']} "
          f"precision@{ev['flag_threshold']}={ev['precision_at_threshold']} recall={ev['recall_at_threshold']}")


if __name__ == "__main__":
    main()
