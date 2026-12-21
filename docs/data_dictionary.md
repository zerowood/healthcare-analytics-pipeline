# Data dictionary

All data is synthetic. Codes use public standards (ICD-10-CM). Columns marked **PK** are
primary keys and are tested for `not_null` and `unique`.

## Raw extracts (`data/raw/*.csv` → `raw.*`)

### patients
| Column | Type | Description |
|---|---|---|
| patient_id **PK** | string | Synthetic identifier, `pat-NNNNNNN` |
| birth_date | date | Date of birth (synthetic) |
| sex | string | `F` or `M` |
| race | string | US Census-style category |
| ethnicity | string | `Hispanic or Latino` / `Not Hispanic or Latino` |
| zip3 | string | First three digits of ZIP code (Safe Harbor-compatible) |
| payer | string | `Medicare`, `Medicaid`, `Commercial`, `Self-pay` |

### facilities
| Column | Type | Description |
|---|---|---|
| facility_id **PK** | string | `FACNNN` |
| facility_name | string | Fictional name |
| facility_type | string | Academic Medical Center, Community Hospital, Critical Access Hospital |
| state | string | Two-letter state |
| zip3 | string | Three-digit ZIP prefix |
| bed_count | int | Licensed beds |

### encounters
| Column | Type | Description |
|---|---|---|
| encounter_id **PK** | string | `enc-NNNNNNNN` |
| patient_id | string | FK → patients |
| facility_id | string | FK → facilities |
| encounter_class | string | `ambulatory`, `emergency`, `inpatient`, `outpatient` |
| start_ts / end_ts | timestamp | Admission / discharge (or visit start / end) |
| primary_dx_code | string | ICD-10-CM code |
| discharge_disposition | string | `home`, `home_health`, `skilled_nursing`, `left_ama`, `expired` (inpatient and ED) |
| payer | string | Payer at the time of the encounter |

### conditions
| Column | Type | Description |
|---|---|---|
| condition_id **PK** | string | `cnd-NNNNNNNN` |
| patient_id | string | FK → patients |
| code | string | ICD-10-CM code |
| description | string | Code description |
| onset_date | date | Date first recorded |

## Audit tables
| Table | Description |
|---|---|
| `raw._quarantine` | Rows that failed a data contract: table, reason(s), the original record as JSON, load time |
| `audit.load_log` | One row per file load: SHA-256 checksum, rows read / loaded / quarantined |
| `audit.dq_results` | One row per data quality check per run: failures, severity, pass/fail |

## Marts

### fct_readmissions (one row per inpatient stay)
| Column | Type | Description |
|---|---|---|
| encounter_id **PK** | string | Index stay |
| patient_id, facility_id | string | Keys to dimensions |
| admit_date, discharge_date, discharge_month | date | Stay dates |
| age_at_admission | int | Age on admission, capped at 90 (Safe Harbor) |
| age_band | string | `18-44`, `45-64`, `65-74`, `75-84`, `85+` |
| sex, race, ethnicity | string | Used **only** for fairness auditing, never as model inputs |
| payer | string | Payer for the stay |
| length_of_stay_days | decimal | Hours in hospital / 24 |
| admission_dx_category | string | Grouped primary diagnosis (heart_failure, copd, pneumonia, sepsis, acute_mi, uti, surgical, hip_fracture, other) |
| discharge_disposition | string | Where the patient went after discharge |
| chronic_condition_count | int | Chronic condition groups diagnosed on or before admission (0 to 6) |
| has_diabetes, has_heart_failure, has_copd, has_ckd, has_hypertension, has_depression | int (0/1) | Point-in-time comorbidity flags |
| prior_inpatient_365d | int | Inpatient discharges in the 365 days before admission |
| prior_ed_visits_365d | int | ED visits in the 365 days before admission |
| days_to_next_admission | int | Days from discharge to the next inpatient admission (null if none) |
| readmitted_30d | int (0/1) | **Label**: next inpatient admission within 0 to 30 days of discharge |
| is_eligible_index | boolean | Discharged alive and a full 30-day follow-up window exists |

### mart_readmission_summary (one row per facility per month)
| Column | Description |
|---|---|
| facility_id, facility_name, facility_type | Facility |
| discharge_month | Month of discharge |
| index_discharges | Eligible index discharges |
| readmissions_30d | Of those, readmitted within 30 days |
| readmission_rate_30d | readmissions_30d / index_discharges |
| avg_length_of_stay_days | Mean length of stay |

### ml.readmission_scores (one row per eligible index stay)
| Column | Description |
|---|---|
| encounter_id, patient_id, facility_id, discharge_date | Keys |
| risk_score | Predicted probability of 30-day readmission |
| high_risk_flag | Score is in the top `alert_top_pct` of the test period |
| split | `train` or `test` |

### Other marts
* `dim_patient`: one row per patient with demographics and encounter counts.
* `dim_facility`: one row per facility.
* `fct_encounters`: one row per encounter for known patients and facilities, with `dx_category` and `start_month`.
