from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hcpipeline.ml.evaluate import (
    alert_threshold,
    calibration_table,
    classification_report,
    fairness_report,
    fairness_summary,
    wilson_interval,
)


def test_alert_threshold_flags_requested_share() -> None:
    scores = np.linspace(0, 1, 1000)
    threshold = alert_threshold(scores, 0.2)
    assert (scores >= threshold).mean() == pytest.approx(0.2, abs=0.01)


def test_classification_report_perfect_model() -> None:
    y = np.array([0, 0, 0, 1, 1])
    scores = np.array([0.1, 0.2, 0.3, 0.8, 0.9])
    report = classification_report(y, scores, threshold=0.5)
    assert report["auroc"] == 1.0
    assert report["tpr"] == 1.0 and report["fpr"] == 0.0 and report["ppv"] == 1.0


def test_calibration_table_bins() -> None:
    rng = np.random.default_rng(0)
    p = rng.uniform(size=2000)
    y = (rng.uniform(size=2000) < p).astype(int)
    table = calibration_table(y, p, bins=5)
    assert len(table) == 5
    for row in table:
        assert abs(row["mean_predicted"] - row["observed_rate"]) < 0.08


def test_fairness_report_and_gaps() -> None:
    frame = pd.DataFrame(
        {
            "group": ["a"] * 4 + ["b"] * 4 + ["tiny"],
            "y": [1, 1, 0, 0, 1, 1, 0, 0, 1],
            "score": [0.9, 0.8, 0.1, 0.2, 0.9, 0.1, 0.1, 0.2, 0.9],
        }
    )
    report = fairness_report(frame, "y", "score", ["group"], threshold=0.5, min_group_size=3)
    by_group = report.set_index("group")
    assert by_group.loc["a", "tpr"] == 1.0
    assert by_group.loc["b", "tpr"] == 0.5
    assert pd.isna(by_group.loc["tiny", "tpr"])  # suppressed: below min_group_size
    assert fairness_summary(report)["group"]["tpr_gap"] == 0.5


def test_wilson_interval() -> None:
    assert wilson_interval(0, 0) is None
    low, high = wilson_interval(5, 10)  # type: ignore[misc]
    assert low < 0.5 < high
    assert low == pytest.approx(0.2366, abs=1e-3)
    narrow = wilson_interval(500, 1000)
    assert narrow is not None and narrow[1] - narrow[0] < high - low
