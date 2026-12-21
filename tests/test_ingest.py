from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pytest

from hcpipeline.contracts import CONTRACTS
from hcpipeline.ingest import (
    QuarantineThresholdError,
    SchemaError,
    _ensure_schemas,
    load_table,
    validate_frame,
)


def _encounters(rows: list[dict[str, str | None]]) -> pd.DataFrame:
    base = {
        "encounter_id": "enc-1",
        "patient_id": "pat-0000001",
        "facility_id": "FAC001",
        "encounter_class": "inpatient",
        "start_ts": "2024-01-01 10:00:00",
        "end_ts": "2024-01-03 10:00:00",
        "primary_dx_code": "J18.9",
        "discharge_disposition": "home",
        "payer": "Medicare",
    }
    return pd.DataFrame([base | r for r in rows])


def test_valid_rows_pass_and_are_typed() -> None:
    result = validate_frame(_encounters([{}]), CONTRACTS["encounters"])
    assert len(result.valid) == 1 and result.rejected.empty
    assert pd.api.types.is_datetime64_any_dtype(result.valid["start_ts"])


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"patient_id": None}, "patient_id:null"),
        ({"encounter_class": "telepathy"}, "encounter_class:not_allowed"),
        ({"start_ts": "not-a-date"}, "start_ts:invalid_timestamp"),
        ({"end_ts": "2023-12-31 00:00:00"}, "end_before_start"),
        ({"primary_dx_code": "bad code"}, "primary_dx_code:bad_format"),
    ],
)
def test_bad_rows_are_quarantined_with_reason(override: dict[str, str | None], reason: str) -> None:
    frame = _encounters([{"encounter_id": "enc-0"}, {"encounter_id": "enc-1", **override}])
    result = validate_frame(frame, CONTRACTS["encounters"])
    assert len(result.valid) == 1
    assert result.rejected["_reject_reason"].str.contains(reason).all()


def test_duplicate_primary_keys_keep_first() -> None:
    result = validate_frame(_encounters([{}, {}]), CONTRACTS["encounters"])
    assert len(result.valid) == 1
    assert result.rejected["_reject_reason"].iloc[0] == "duplicate_primary_key"


def test_missing_columns_raise() -> None:
    with pytest.raises(SchemaError, match="missing required columns"):
        validate_frame(_encounters([{}]).drop(columns="payer"), CONTRACTS["encounters"])


def test_load_table_writes_audit_and_quarantine(
    tmp_path: Path, con: duckdb.DuckDBPyConnection
) -> None:
    path = tmp_path / "encounters.csv"
    _encounters(
        [{"encounter_id": f"enc-{i}"} for i in range(19)]
        + [{"encounter_id": "enc-x", "patient_id": None}]
    ).to_csv(path, index=False)
    _ensure_schemas(con)
    load_table(con, path, CONTRACTS["encounters"], max_quarantine_rate=0.1)
    assert con.execute("SELECT count(*) FROM raw.encounters").fetchall() == [(19,)]
    assert con.execute("SELECT count(*) FROM raw._quarantine").fetchall() == [(1,)]
    log = con.execute("SELECT rows_read, rows_loaded, rows_quarantined FROM audit.load_log")
    assert log.fetchall() == [(20, 19, 1)]

    # Re-loading is idempotent: tables are replaced, not appended to.
    load_table(con, path, CONTRACTS["encounters"], max_quarantine_rate=0.1)
    assert con.execute("SELECT count(*) FROM raw.encounters").fetchall() == [(19,)]
    assert con.execute("SELECT count(*) FROM raw._quarantine").fetchall() == [(1,)]


def test_quarantine_threshold_stops_the_load(
    tmp_path: Path, con: duckdb.DuckDBPyConnection
) -> None:
    path = tmp_path / "encounters.csv"
    _encounters([{"encounter_id": "a"}, {"encounter_id": "b", "patient_id": None}]).to_csv(
        path, index=False
    )
    _ensure_schemas(con)
    with pytest.raises(QuarantineThresholdError):
        load_table(con, path, CONTRACTS["encounters"], max_quarantine_rate=0.1)
