"""Train, select and evaluate a 30-day readmission risk model.

* Reads point-in-time features from ``marts.fct_readmissions``.
* Temporal split: train on earlier discharges, test on the most recent period, which
  mirrors how a model is deployed (fit on the past, score the future).
* Model selection on a time-ordered validation slice of the training period, then
  refit on the whole training period and evaluate once on the untouched test set.
* Protected attributes are excluded from features and used only for the fairness audit.
* Scores are written back to ``ml.readmission_scores`` for BI and care-management lists.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from hcpipeline import __version__
from hcpipeline.config import ModelConfig
from hcpipeline.ml.evaluate import (
    alert_threshold,
    calibration_table,
    classification_report,
    fairness_report,
    fairness_summary,
)
from hcpipeline.ml.model_card import render_model_card

logger = logging.getLogger(__name__)

FEATURE_TABLE = "marts.fct_readmissions"


@dataclass
class TrainingResult:
    model_name: str
    metrics: dict[str, Any]
    fairness: pd.DataFrame
    artifacts: dict[str, Path]


def load_training_frame(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    frame = con.execute(
        f"SELECT * FROM {FEATURE_TABLE} WHERE is_eligible_index ORDER BY admit_date, encounter_id"
    ).df()
    if frame.empty:
        raise ValueError(f"No eligible index stays found in {FEATURE_TABLE}")
    frame["admit_date"] = pd.to_datetime(frame["admit_date"])
    return frame


def build_pipeline(name: str, cfg: ModelConfig) -> Pipeline:
    preprocess = ColumnTransformer(
        [
            ("num", StandardScaler(), cfg.numeric_features),
            (
                "cat",
                OneHotEncoder(handle_unknown="ignore", min_frequency=20),
                cfg.categorical_features,
            ),
        ],
        verbose_feature_names_out=False,
    )
    if name == "logistic_regression":
        estimator: Any = LogisticRegression(max_iter=2000)
    elif name == "gradient_boosting":
        estimator = HistGradientBoostingClassifier(
            max_iter=300,
            learning_rate=0.05,
            max_leaf_nodes=15,
            l2_regularization=1.0,
            early_stopping=True,
            validation_fraction=0.15,
            random_state=cfg.random_state,
        )
    else:  # pragma: no cover - guarded by config validation
        raise ValueError(f"Unknown model '{name}'")
    return Pipeline([("preprocess", preprocess), ("model", estimator)])


def temporal_split(
    frame: pd.DataFrame,
    cfg: ModelConfig,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    cutoff = pd.Timestamp(cfg.test_start_date)
    train = frame[frame["admit_date"] < cutoff]
    test = frame[frame["admit_date"] >= cutoff]
    if train.empty or test.empty:
        raise ValueError(f"test_start_date {cfg.test_start_date} leaves an empty train or test set")
    return train, test


def _features(frame: pd.DataFrame, cfg: ModelConfig) -> pd.DataFrame:
    return frame[cfg.numeric_features + cfg.categorical_features]


def select_model(train: pd.DataFrame, cfg: ModelConfig) -> tuple[str, dict[str, float]]:
    """Pick the candidate with the best AUPRC on the latest slice of the training period."""
    split = int(len(train) * (1 - cfg.validation_fraction))
    fit, val = train.iloc[:split], train.iloc[split:]
    scores: dict[str, float] = {}
    for name in cfg.candidates:
        pipe = build_pipeline(name, cfg).fit(_features(fit, cfg), fit[cfg.target])
        proba = pipe.predict_proba(_features(val, cfg))[:, 1]
        scores[name] = float(average_precision_score(val[cfg.target], proba))
        logger.info("Candidate %-20s validation AUPRC %.4f", name, scores[name])
    best = max(scores, key=lambda k: scores[k])
    return best, scores


def train_and_evaluate(
    con: duckdb.DuckDBPyConnection,
    cfg: ModelConfig,
    artifacts_dir: Path,
) -> TrainingResult:
    frame = load_training_frame(con)
    train, test = temporal_split(frame, cfg)
    logger.info(
        "Train %d discharges, test %d discharges (cutoff %s)",
        len(train),
        len(test),
        cfg.test_start_date,
    )

    best, validation_scores = select_model(train, cfg)
    model = build_pipeline(best, cfg).fit(_features(train, cfg), train[cfg.target])

    test = test.copy()
    test["risk_score"] = model.predict_proba(_features(test, cfg))[:, 1]
    y_test = test[cfg.target].to_numpy()
    scores = test["risk_score"].to_numpy()
    threshold = alert_threshold(scores, cfg.alert_top_pct)

    # Simple rule a hospital might already use: rank by prior-year admissions
    # (ties broken by chronic burden) and flag the same share of discharges.
    baseline = (
        (test["prior_inpatient_365d"] + test["chronic_condition_count"] / 10)
        .rank(method="first", pct=True)
        .to_numpy()
    )
    metrics: dict[str, Any] = {
        "model": best,
        "package_version": __version__,
        "trained_at": datetime.now(tz=UTC).isoformat(timespec="seconds"),
        "train_rows": len(train),
        "test_rows": len(test),
        "test_start_date": cfg.test_start_date.isoformat(),
        "alert_top_pct": cfg.alert_top_pct,
        "validation_auprc": validation_scores,
        "test": classification_report(y_test, scores, threshold),
        "baseline_prior_admissions": classification_report(
            y_test,
            baseline,
            alert_threshold(baseline, cfg.alert_top_pct),
        ),
        "calibration": calibration_table(y_test, scores),
    }

    fairness = fairness_report(
        test,
        cfg.target,
        "risk_score",
        cfg.fairness_attributes,
        threshold,
        cfg.min_group_size,
    )
    metrics["fairness_gaps"] = fairness_summary(fairness)

    artifacts = _save_artifacts(model, metrics, fairness, cfg, artifacts_dir)
    _write_scores(con, model, frame, cfg, threshold)
    t = metrics["test"]
    logger.info(
        "Test AUROC %.3f | AUPRC %.3f | Brier %.3f | recall@top%d%% %.2f",
        t["auroc"],
        t["auprc"],
        t["brier"],
        int(cfg.alert_top_pct * 100),
        t["tpr"],
    )
    return TrainingResult(best, metrics, fairness, artifacts)


def _feature_importance(model: Pipeline) -> list[dict[str, Any]]:
    est = model.named_steps["model"]
    names = model.named_steps["preprocess"].get_feature_names_out()
    if hasattr(est, "coef_"):
        weights = est.coef_[0]
        order = np.argsort(-np.abs(weights))[:12]
        return [
            {"feature": str(names[i]), "coefficient": round(float(weights[i]), 4)} for i in order
        ]
    return []


def _save_artifacts(
    model: Pipeline,
    metrics: dict[str, Any],
    fairness: pd.DataFrame,
    cfg: ModelConfig,
    artifacts_dir: Path,
) -> dict[str, Path]:
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    metrics["top_features"] = _feature_importance(model)
    paths = {
        "model": artifacts_dir / "readmission_model.joblib",
        "metrics": artifacts_dir / "metrics.json",
        "fairness": artifacts_dir / "fairness_report.csv",
        "model_card": artifacts_dir / "model_card.md",
    }
    joblib.dump(model, paths["model"])
    paths["metrics"].write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")
    fairness.round(4).to_csv(paths["fairness"], index=False)
    paths["model_card"].write_text(render_model_card(metrics, fairness, cfg), encoding="utf-8")
    logger.info("Saved model artifacts to %s", artifacts_dir)
    return paths


def _write_scores(
    con: duckdb.DuckDBPyConnection,
    model: Pipeline,
    frame: pd.DataFrame,
    cfg: ModelConfig,
    threshold: float,
) -> None:
    scored = frame[["encounter_id", "patient_id", "facility_id", "discharge_date"]].copy()
    scored["risk_score"] = model.predict_proba(_features(frame, cfg))[:, 1].round(5)
    scored["high_risk_flag"] = scored["risk_score"] >= threshold
    scored["split"] = np.where(
        frame["admit_date"] >= pd.Timestamp(cfg.test_start_date), "test", "train"
    )
    con.execute("CREATE SCHEMA IF NOT EXISTS ml")
    con.register("_scores", scored)
    try:
        con.execute("CREATE OR REPLACE TABLE ml.readmission_scores AS SELECT * FROM _scores")
    finally:
        con.unregister("_scores")
