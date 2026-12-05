"""Model training determinism, artifact loading, anomaly separation. / Model eğitimi ve yükleme testleri."""

from __future__ import annotations

import json

import numpy as np
import pytest

from fraud_service.config import DEFAULT_ARTIFACT_DIR
from fraud_service.domain.features import FEATURE_NAMES
from fraud_service.ml import train as tr
from fraud_service.ml.model import load_model, normalise
from fraud_service.ml.synthetic import generate_anomalies, make_dataset

SMALL = tr.TrainConfig(seed=7, n_normal=1500, n_estimators=60, eval_normal=600, eval_anomalies=60)


@pytest.fixture(scope="module")
def small_model():
    return tr.train_model(SMALL)


def test_dataset_is_deterministic_and_shaped():
    x1, y1 = make_dataset(11, 300, 20)
    x2, y2 = make_dataset(11, 300, 20)
    assert x1.shape == (320, len(FEATURE_NAMES))
    assert np.array_equal(x1, x2) and np.array_equal(y1, y2) and int(y1.sum()) == 20
    x3, _ = make_dataset(12, 300, 20)
    assert not np.array_equal(x1, x3)


def test_anomaly_archetypes_cover_all_types():
    _, kinds = generate_anomalies(np.random.default_rng(3), 200)
    assert set(kinds.tolist()) == {0, 1, 2, 3, 4}


def test_training_is_deterministic(small_model):
    again = tr.train_model(SMALL)
    x, _ = make_dataset(99, 200, 20)
    assert np.array_equal(small_model.score_batch(x), again.score_batch(x))
    assert small_model.calibration["lo"] == again.calibration["lo"]


def test_injected_anomalies_score_higher_than_normal_on_held_out_data(small_model):
    x, y = make_dataset(SMALL.seed + 100, 800, 80)  # held-out: unseen seed / görülmemiş tohum
    scores = small_model.score_batch(x)
    assert scores.min() >= 0.0 and scores.max() <= 1.0
    assert scores[y == 1].mean() > scores[y == 0].mean() + 0.4
    assert np.median(scores[y == 1]) > np.percentile(scores[y == 0], 95)
    ev = small_model.metadata["evaluation"]
    assert ev["roc_auc"] > 0.95 and ev["mean_score_anomaly"] > ev["mean_score_normal"]


def test_save_and_load_roundtrip(small_model, tmp_path):
    _model_path, meta_path = tr.save_model(small_model, tmp_path)
    loaded = load_model(tmp_path, tr.MODEL_VERSION)
    assert loaded is not None and loaded.version == "iforest-v1"
    x, _ = make_dataset(5, 50, 5)
    assert np.allclose(loaded.score_batch(x), small_model.score_batch(x))
    meta = json.loads(meta_path.read_text())
    assert meta["feature_names"] == list(FEATURE_NAMES) and meta["educational"] is True
    assert meta["contamination"] == SMALL.contamination and "trained_at" in meta
    features = dict(zip(FEATURE_NAMES, x[0].tolist(), strict=True))
    assert 0.0 <= loaded.score(features) <= 1.0 and loaded.trained_at == meta["trained_at"]


def test_missing_artifact_returns_none(tmp_path):
    assert load_model(tmp_path, "iforest-v1") is None


def test_feature_mismatch_is_rejected(small_model, tmp_path):
    import joblib

    joblib.dump({"version": "bad", "estimator": small_model.estimator, "calibration": small_model.calibration,
                 "feature_names": ["a", "b"]}, tmp_path / "bad.joblib")
    with pytest.raises(ValueError):
        load_model(tmp_path, "bad")


def test_shipped_artifact_loads_with_metadata():
    model = load_model(DEFAULT_ARTIFACT_DIR, "iforest-v1")
    assert model is not None and model.version == "iforest-v1"
    meta = model.metadata
    assert meta["feature_names"] == list(FEATURE_NAMES) and meta["contamination"] == 0.02
    for key in ("roc_auc", "average_precision", "precision_at_threshold", "recall_at_threshold"):
        assert key in meta["evaluation"]
    assert meta["educational"] is True


def test_normalise_clips():
    assert normalise(0.1, 0.4, 0.7) == 0.0 and normalise(0.9, 0.4, 0.7) == 1.0
    assert float(normalise(0.55, 0.4, 0.7)) == pytest.approx(0.5)


def test_cli_writes_artifacts(tmp_path, capsys):
    tr.main(["--output-dir", str(tmp_path), "--seed", "3", "--n-normal", "600"])
    assert (tmp_path / "iforest-v1.joblib").exists() and (tmp_path / "iforest-v1.json").exists()
    assert "ROC AUC" in capsys.readouterr().out
