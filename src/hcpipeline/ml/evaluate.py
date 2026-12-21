"""Model evaluation: discrimination, calibration, operating-point and fairness metrics."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    roc_auc_score,
)


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson score interval for a proportion; stable for small groups."""
    if total == 0:
        return None
    p = successes / total
    denom = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denom
    half = z * np.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denom
    return float(max(centre - half, 0.0)), float(min(centre + half, 1.0))


def alert_threshold(scores: np.ndarray, top_pct: float) -> float:
    """Score above which a discharge falls in the top ``top_pct`` riskiest share."""
    return float(np.quantile(scores, 1.0 - top_pct))


def _rates(y: np.ndarray, flagged: np.ndarray) -> dict[str, float | None]:
    tp = int(np.sum(flagged & (y == 1)))
    fp = int(np.sum(flagged & (y == 0)))
    fn = int(np.sum(~flagged & (y == 1)))
    tn = int(np.sum(~flagged & (y == 0)))
    return {
        "flag_rate": float(flagged.mean()) if len(y) else None,
        "tpr": tp / (tp + fn) if tp + fn else None,  # sensitivity / recall
        "fpr": fp / (fp + tn) if fp + tn else None,
        "ppv": tp / (tp + fp) if tp + fp else None,  # precision
    }


def calibration_table(y: np.ndarray, scores: np.ndarray, bins: int = 10) -> list[dict[str, Any]]:
    frame = pd.DataFrame({"y": y, "p": scores})
    frame["bin"] = pd.qcut(frame["p"], q=bins, labels=False, duplicates="drop")
    grouped = frame.groupby("bin").agg(
        n=("y", "size"), mean_predicted=("p", "mean"), observed_rate=("y", "mean")
    )
    return [
        {
            "bin": int(rec["bin"]),
            "n": int(rec["n"]),
            "mean_predicted": round(float(rec["mean_predicted"]), 4),
            "observed_rate": round(float(rec["observed_rate"]), 4),
        }
        for rec in grouped.reset_index().to_dict("records")
    ]


def classification_report(y: np.ndarray, scores: np.ndarray, threshold: float) -> dict[str, Any]:
    flagged = scores >= threshold
    report: dict[str, Any] = {
        "n": len(y),
        "prevalence": float(np.mean(y)),
        "auroc": float(roc_auc_score(y, scores)),
        "auprc": float(average_precision_score(y, scores)),
        "brier": float(brier_score_loss(y, scores)),
        "threshold": threshold,
    }
    report.update(_rates(y, flagged))
    return report


def fairness_report(
    frame: pd.DataFrame,
    y_col: str,
    score_col: str,
    attributes: list[str],
    threshold: float,
    min_group_size: int,
) -> pd.DataFrame:
    """Per-subgroup metrics at a shared threshold.

    Groups smaller than ``min_group_size`` are reported with counts only so that small
    cells don't produce unstable (and potentially re-identifying) statistics.
    """
    rows: list[dict[str, Any]] = []
    for attr in attributes:
        for group, sub in frame.groupby(attr, dropna=False):
            y = sub[y_col].to_numpy()
            s = sub[score_col].to_numpy()
            row: dict[str, Any] = {
                "attribute": attr,
                "group": str(group),
                "n": len(sub),
                "prevalence": float(y.mean()),
            }
            if len(sub) >= min_group_size:
                flagged = s >= threshold
                row.update(_rates(y, flagged))
                interval = wilson_interval(int(np.sum(flagged & (y == 1))), int(np.sum(y == 1)))
                row["tpr_ci_low"], row["tpr_ci_high"] = interval or (None, None)
                row["auroc"] = float(roc_auc_score(y, s)) if len(np.unique(y)) == 2 else None
                row["mean_score"] = float(s.mean())
            rows.append(row)
    return pd.DataFrame(rows)


def fairness_summary(report: pd.DataFrame) -> dict[str, dict[str, float | None]]:
    """Largest gap between subgroups per attribute for the key rates.

    ``tpr_gap`` is the equal-opportunity difference: how much more often truly
    high-risk patients in one group get flagged than in another.
    """
    summary: dict[str, dict[str, float | None]] = {}
    for attr, sub in report.groupby("attribute"):
        out: dict[str, float | None] = {}
        for metric in ("tpr", "fpr", "flag_rate", "auroc"):
            if metric in sub:
                values = sub[metric].dropna()
                out[f"{metric}_gap"] = (
                    round(float(values.max() - values.min()), 4) if len(values) > 1 else None
                )
        summary[str(attr)] = out
    return summary
