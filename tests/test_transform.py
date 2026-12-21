from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pytest

from hcpipeline.transform import (
    ModelGraphError,
    compile_sql,
    discover_models,
    execution_order,
    run_models,
    select_models,
)


def _write(root: Path, layer: str, name: str, sql: str) -> None:
    (root / layer).mkdir(parents=True, exist_ok=True)
    (root / layer / f"{name}.sql").write_text(sql)


def test_repo_models_form_a_valid_dag(repo_root: Path) -> None:
    models = discover_models(repo_root / "sql" / "models")
    order = execution_order(models)
    for name, model in models.items():
        for dep in model.depends_on:
            assert order.index(dep) < order.index(name)
    assert models["fct_readmissions"].materialized == "table"
    assert models["stg_patients"].schema == "staging"


def test_compile_resolves_refs_and_sources(tmp_path: Path) -> None:
    _write(tmp_path, "staging", "a", "select * from {{ source('raw', 'x') }}")
    _write(tmp_path, "marts", "b", "select * from {{ ref('a') }}")
    models = discover_models(tmp_path)
    assert compile_sql(models["a"], models) == "select * from raw.x"
    assert compile_sql(models["b"], models) == "select * from staging.a"


def test_unknown_ref_and_cycles_are_errors(tmp_path: Path) -> None:
    _write(tmp_path, "staging", "a", "select * from {{ ref('missing') }}")
    with pytest.raises(ModelGraphError, match="unknown model"):
        execution_order(discover_models(tmp_path))

    cyc = tmp_path / "cyc"
    _write(cyc, "staging", "a", "select * from {{ ref('b') }}")
    _write(cyc, "staging", "b", "select * from {{ ref('a') }}")
    with pytest.raises(ModelGraphError, match="Cycle"):
        execution_order(discover_models(cyc))


def test_selectors(repo_root: Path) -> None:
    models = discover_models(repo_root / "sql" / "models")
    assert select_models(models, "layer:staging") == {
        "stg_patients",
        "stg_encounters",
        "stg_conditions",
        "stg_facilities",
    }
    upstream = select_models(models, "+fct_readmissions")
    assert {"fct_readmissions", "int_inpatient_stays", "stg_encounters"} <= upstream
    assert "fct_encounters" not in upstream


def _seed_raw(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE SCHEMA raw")
    patients = pd.DataFrame(
        {
            "patient_id": ["p1", "p2"],
            "birth_date": pd.to_datetime(["1950-06-15", "1930-01-01"]),
            "sex": ["F", "M"],
            "race": ["White", None],
            "ethnicity": ["Not Hispanic or Latino"] * 2,
            "zip3": ["232", "220"],
            "payer": ["Medicare", "Medicare"],
        }
    )
    facilities = pd.DataFrame(
        {
            "facility_id": ["FAC001"],
            "facility_name": ["Synthetic A"],
            "facility_type": ["Community Hospital"],
            "state": ["VA"],
            "zip3": ["232"],
            "bed_count": [120],
        }
    )
    ts = pd.to_datetime
    encounters = pd.DataFrame(
        {
            "encounter_id": ["e1", "e2", "e3", "e4", "e5"],
            "patient_id": ["p1", "p1", "p1", "p2", "p1"],
            "facility_id": ["FAC001"] * 5,
            "encounter_class": ["inpatient", "inpatient", "inpatient", "inpatient", "emergency"],
            # e1 -> e2 is 20 days after discharge (readmission); e2 -> e3 is 60 days (not).
            "start_ts": ts(
                [
                    "2024-01-01 08:00",
                    "2024-01-25 08:00",
                    "2024-03-29 08:00",
                    "2024-12-20 08:00",
                    "2023-12-01 08:00",
                ]
            ),
            "end_ts": ts(
                [
                    "2024-01-05 08:00",
                    "2024-01-29 08:00",
                    "2024-04-01 08:00",
                    "2024-12-22 08:00",
                    "2023-12-01 12:00",
                ]
            ),
            "primary_dx_code": ["I50.9", "I50.9", "J18.9", "A41.9", "R07.9"],
            "discharge_disposition": ["home", "skilled_nursing", "home", "home", "home"],
            "payer": ["Medicare"] * 5,
        }
    )
    conditions = pd.DataFrame(
        {
            "condition_id": ["c1", "c2"],
            "patient_id": ["p1", "p1"],
            "code": ["E11.9", "N18.3"],
            "description": ["dm", "ckd"],
            # CKD onset is after the first admission, so it must not count for e1.
            "onset_date": pd.to_datetime(["2020-01-01", "2024-02-15"]),
        }
    )
    for name, frame in {
        "patients": patients,
        "facilities": facilities,
        "encounters": encounters,
        "conditions": conditions,
    }.items():
        con.register("_f", frame)
        con.execute(f"CREATE TABLE raw.{name} AS SELECT * FROM _f")
        con.unregister("_f")


def test_readmission_label_and_point_in_time_features(
    repo_root: Path, con: duckdb.DuckDBPyConnection
) -> None:
    _seed_raw(con)
    run_models(con, repo_root / "sql" / "models")
    rows = (
        con.execute("SELECT * FROM marts.fct_readmissions ORDER BY encounter_id")
        .df()
        .set_index("encounter_id")
    )

    assert rows.loc["e1", "readmitted_30d"] == 1
    assert rows.loc["e1", "days_to_next_admission"] == 20
    assert rows.loc["e2", "readmitted_30d"] == 0
    assert rows.loc["e3", "readmitted_30d"] == 0  # last stay, no follow-up admission

    # Point-in-time comorbidities: diabetes only at e1, diabetes + CKD by e3.
    assert rows.loc["e1", "chronic_condition_count"] == 1
    assert rows.loc["e3", "chronic_condition_count"] == 2
    assert rows.loc["e3", "has_ckd"] == 1 and rows.loc["e1", "has_ckd"] == 0

    # Prior utilization looks back 365 days from admission.
    assert rows.loc["e1", "prior_ed_visits_365d"] == 1
    assert rows.loc["e2", "prior_inpatient_365d"] == 1
    assert rows.loc["e3", "prior_inpatient_365d"] == 2

    # Ages: 73 at e1; patient born 1930 is capped at 90 (HIPAA Safe Harbor).
    assert rows.loc["e1", "age_at_admission"] == 73
    assert rows.loc["e4", "age_at_admission"] == 90
    assert rows.loc["e4", "age_band"] == "85+"

    # e4 discharged 2024-12-22; data ends 2024-12-20, so no full follow-up window.
    assert not rows.loc["e4", "is_eligible_index"]
    assert rows.loc["e1", "is_eligible_index"]


def test_run_models_is_rerunnable(repo_root: Path, con: duckdb.DuckDBPyConnection) -> None:
    _seed_raw(con)
    first = run_models(con, repo_root / "sql" / "models")
    second = run_models(con, repo_root / "sql" / "models")
    assert first == second
