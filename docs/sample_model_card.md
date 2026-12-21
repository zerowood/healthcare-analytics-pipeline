# Model card: 30-day readmission risk

> Generated automatically by `hcpipeline train` on 2026-12-21T03:35:18+00:00.
> Trained and evaluated **only on synthetic data**. Not for clinical use.

## Intended use
Rank adult inpatient discharges by risk of an unplanned readmission within 30 days so a
care-management team can prioritize follow-up calls, medication reconciliation and
early clinic visits. The model supports a human decision; it must not be used to deny or
ration care.

## Model
* Selected algorithm: **logistic_regression** (candidates: logistic_regression, gradient_boosting;
  selected on validation AUPRC: logistic_regression 0.465, gradient_boosting 0.453)
* Features: age_at_admission, length_of_stay_days, prior_inpatient_365d, prior_ed_visits_365d, chronic_condition_count, has_diabetes, has_heart_failure, has_copd, has_ckd, has_hypertension, has_depression, discharge_disposition, admission_dx_category, payer
* Excluded from features on purpose: sex, race, ethnicity (audited below instead)
* Training rows: 4,699 discharges before 2025-01-01;
  test rows: 1,190 discharges on or after it (temporal hold-out)

## Performance on the hold-out period
| Metric | Model | Baseline (prior admissions rule) |
|---|---|---|
| AUROC | 0.770 | 0.712 |
| AUPRC | 0.454 | 0.379 |
| Brier score | 0.128 | n/a |
| Recall when flagging top 20% | 0.455 | 0.419 |
| Precision when flagging top 20% | 0.424 | 0.391 |

Observed readmission rate in the test period: 0.187.

### Calibration (deciles of predicted risk)
| bin | n | mean_predicted | observed_rate |
|---|---|---|---|
| 0 | 119 | 0.031 | 0.042 |
| 1 | 119 | 0.046 | 0.042 |
| 2 | 119 | 0.061 | 0.017 |
| 3 | 119 | 0.079 | 0.084 |
| 4 | 119 | 0.103 | 0.168 |
| 5 | 119 | 0.132 | 0.143 |
| 6 | 119 | 0.175 | 0.193 |
| 7 | 119 | 0.230 | 0.328 |
| 8 | 119 | 0.313 | 0.328 |
| 9 | 119 | 0.523 | 0.521 |

### Most influential features
| feature | coefficient |
|---|---|
| discharge_disposition_left_ama | 0.576 |
| discharge_disposition_home | -0.448 |
| age_at_admission | 0.436 |
| payer_Medicaid | 0.328 |
| discharge_disposition_home_health | -0.272 |
| admission_dx_category_heart_failure | -0.242 |
| prior_inpatient_365d | 0.202 |
| admission_dx_category_sepsis | 0.192 |
| payer_Commercial | -0.191 |
| admission_dx_category_pneumonia | 0.187 |
| chronic_condition_count | 0.173 |
| length_of_stay_days | 0.167 |

## Fairness audit
Metrics at the shared top-20% threshold. Groups with fewer than 100
test discharges show counts only.

| attribute | group | n | prevalence | flag_rate | tpr | tpr_ci_low | tpr_ci_high | fpr | ppv | auroc |
|---|---|---|---|---|---|---|---|---|---|---|
| sex | F | 559 | 0.172 | 0.179 | 0.375 | 0.285 | 0.475 | 0.138 | 0.360 | 0.779 |
| sex | M | 631 | 0.200 | 0.219 | 0.516 | 0.429 | 0.601 | 0.145 | 0.471 | 0.765 |
| race | American Indian or Alaska Native | 11 | 0.273 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| race | Asian | 78 | 0.205 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| race | Black | 218 | 0.197 | 0.216 | 0.419 | 0.284 | 0.567 | 0.166 | 0.383 | 0.719 |
| race | Other | 125 | 0.136 | 0.136 | 0.118 | 0.033 | 0.343 | 0.139 | 0.118 | 0.667 |
| race | White | 758 | 0.189 | 0.201 | 0.497 | 0.416 | 0.577 | 0.132 | 0.467 | 0.793 |
| ethnicity | Hispanic or Latino | 134 | 0.231 | 0.306 | 0.742 | 0.568 | 0.863 | 0.175 | 0.561 | 0.861 |
| ethnicity | Not Hispanic or Latino | 1056 | 0.181 | 0.187 | 0.408 | 0.341 | 0.479 | 0.138 | 0.396 | 0.755 |
| payer | Commercial | 400 | 0.072 | 0.025 | 0.103 | 0.036 | 0.264 | 0.019 | 0.300 | 0.667 |
| payer | Medicaid | 210 | 0.200 | 0.229 | 0.476 | 0.334 | 0.623 | 0.167 | 0.417 | 0.765 |
| payer | Medicare | 523 | 0.275 | 0.333 | 0.535 | 0.453 | 0.614 | 0.256 | 0.443 | 0.716 |
| payer | Self-pay | 57 | 0.123 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| age_band | 18-44 | 192 | 0.036 | 0.000 | 0.000 | 0.000 | 0.354 | 0.000 | n/a | 0.399 |
| age_band | 45-64 | 311 | 0.100 | 0.010 | 0.000 | 0.000 | 0.110 | 0.011 | 0.000 | 0.716 |
| age_band | 65-74 | 165 | 0.170 | 0.018 | 0.036 | 0.006 | 0.177 | 0.015 | 0.333 | 0.657 |
| age_band | 75-84 | 175 | 0.200 | 0.223 | 0.400 | 0.256 | 0.564 | 0.179 | 0.359 | 0.684 |
| age_band | 85+ | 347 | 0.349 | 0.556 | 0.711 | 0.624 | 0.784 | 0.473 | 0.446 | 0.699 |

Largest gap between groups:

| attribute | tpr_gap | fpr_gap | flag_rate_gap | auroc_gap |
|---|---|---|---|---|
| age_band | 0.711 | 0.473 | 0.556 | 0.317 |
| ethnicity | 0.334 | 0.037 | 0.119 | 0.105 |
| payer | 0.431 | 0.237 | 0.308 | 0.098 |
| race | 0.379 | 0.034 | 0.080 | 0.126 |
| sex | 0.141 | 0.006 | 0.040 | 0.014 |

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
