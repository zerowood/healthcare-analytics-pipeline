"""Render a Markdown model card from training metrics (after Mitchell et al., 2019)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from hcpipeline.config import ModelConfig


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


_INT_COLUMNS = {"n", "bin"}


def _table(frame: pd.DataFrame) -> str:
    cols = list(frame.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in frame.to_dict("records"):
        cells = [
            str(int(row[c])) if c in _INT_COLUMNS and pd.notna(row[c]) else _fmt(row[c])
            for c in cols
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def render_model_card(metrics: dict[str, Any], fairness: pd.DataFrame, cfg: ModelConfig) -> str:
    t = metrics["test"]
    b = metrics["baseline_prior_admissions"]
    pct = int(cfg.alert_top_pct * 100)
    fair_cols = [
        c
        for c in [
            "attribute",
            "group",
            "n",
            "prevalence",
            "flag_rate",
            "tpr",
            "tpr_ci_low",
            "tpr_ci_high",
            "fpr",
            "ppv",
            "auroc",
        ]
        if c in fairness.columns
    ]
    gaps = pd.DataFrame([{"attribute": k, **v} for k, v in metrics["fairness_gaps"].items()])
    features = metrics.get("top_features") or []
    feature_md = (
        _table(pd.DataFrame(features))
        if features
        else "_Gradient boosting selected; see permutation importance in a notebook._"
    )
    calib = pd.DataFrame(metrics["calibration"])
    val_scores = ", ".join(f"{k} {v:.3f}" for k, v in metrics["validation_auprc"].items())

    return f"""# Model card: 30-day readmission risk

> Generated automatically by `hcpipeline train` on {metrics["trained_at"]}.
> Trained and evaluated **only on synthetic data**. Not for clinical use.

## Intended use
Rank adult inpatient discharges by risk of an unplanned readmission within 30 days so a
care-management team can prioritize follow-up calls, medication reconciliation and
early clinic visits. The model supports a human decision; it must not be used to deny or
ration care.

## Model
* Selected algorithm: **{metrics["model"]}** (candidates: {", ".join(cfg.candidates)};
  selected on validation AUPRC: {val_scores})
* Features: {", ".join(cfg.numeric_features + cfg.categorical_features)}
* Excluded from features on purpose: sex, race, ethnicity (audited below instead)
* Training rows: {metrics["train_rows"]:,} discharges before {metrics["test_start_date"]};
  test rows: {metrics["test_rows"]:,} discharges on or after it (temporal hold-out)

## Performance on the hold-out period
| Metric | Model | Baseline (prior admissions rule) |
|---|---|---|
| AUROC | {_fmt(t["auroc"])} | {_fmt(b["auroc"])} |
| AUPRC | {_fmt(t["auprc"])} | {_fmt(b["auprc"])} |
| Brier score | {_fmt(t["brier"])} | n/a |
| Recall when flagging top {pct}% | {_fmt(t["tpr"])} | {_fmt(b["tpr"])} |
| Precision when flagging top {pct}% | {_fmt(t["ppv"])} | {_fmt(b["ppv"])} |

Observed readmission rate in the test period: {_fmt(t["prevalence"])}.

### Calibration (deciles of predicted risk)
{_table(calib)}

### Most influential features
{feature_md}

## Fairness audit
Metrics at the shared top-{pct}% threshold. Groups with fewer than {cfg.min_group_size}
test discharges show counts only.

{_table(fairness[fair_cols])}

Largest gap between groups:

{_table(gaps)}

**How to read this.** `tpr_gap` is the equal-opportunity difference: the gap in how often
patients who really were readmitted got flagged. Differences partly reflect different
underlying readmission rates and small-group noise, so read them alongside prevalence
and the 95% confidence interval on recall (`tpr_ci_low` to `tpr_ci_high`): a gap whose
intervals overlap heavily is not yet evidence of bias.
`payer` is used as a feature and is a proxy for socioeconomic status; it is kept because
coverage affects access to post-discharge care, and it is audited here for that reason.

## Limitations and risks
* Synthetic data: the relationships were simulated, so real-world performance is unknown.
* Readmissions to other health systems are invisible in a single-system extract.
* Planned readmissions (e.g. scheduled chemotherapy) are not excluded in this simplified
  label; a production version should apply the CMS planned-readmission algorithm.
* Retrain and re-audit at least quarterly, and monitor calibration drift monthly.

## HIPAA-aware design
See `docs/hipaa_and_security.md`. No direct identifiers are modeled, ages over 89 are
capped at 90 and geography is limited to 3-digit ZIP, in line with Safe Harbor.
"""
