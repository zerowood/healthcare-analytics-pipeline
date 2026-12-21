"""Ingestion: read raw CSV extracts, validate them against contracts, load to DuckDB.

Valid rows land in ``raw.<table>``. Invalid rows land in ``raw._quarantine`` with a
reason, and each load is recorded in ``audit.load_log`` with a file checksum so loads
are traceable and idempotent (re-running replaces the table rather than appending).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

from hcpipeline.contracts import CONTRACTS, ColumnSpec, TableContract

logger = logging.getLogger(__name__)


class SchemaError(ValueError):
    """The file is missing required columns."""


class QuarantineThresholdError(RuntimeError):
    """Too many rows failed validation; the extract is probably broken upstream."""


@dataclass
class ValidationResult:
    table: str
    valid: pd.DataFrame
    rejected: pd.DataFrame

    @property
    def rows_read(self) -> int:
        return len(self.valid) + len(self.rejected)

    @property
    def quarantine_rate(self) -> float:
        return len(self.rejected) / self.rows_read if self.rows_read else 0.0


def _coerce(series: pd.Series, spec: ColumnSpec) -> pd.Series:
    if spec.dtype == "string":
        stripped = series.astype("string").str.strip()
        return stripped.mask(stripped == "")
    if spec.dtype == "int":
        return pd.to_numeric(series, errors="coerce").astype("Int64")
    if spec.dtype == "float":
        return pd.to_numeric(series, errors="coerce").astype("Float64")
    if spec.dtype == "date":
        return pd.to_datetime(series, errors="coerce", format="ISO8601").dt.normalize()
    return pd.to_datetime(series, errors="coerce", format="ISO8601")


def validate_frame(df: pd.DataFrame, contract: TableContract) -> ValidationResult:
    """Apply a contract to a frame of raw string values."""
    missing = [c for c in contract.column_names if c not in df.columns]
    if missing:
        raise SchemaError(f"{contract.name}: missing required columns {missing}")

    df = df[contract.column_names].reset_index(drop=True)
    typed = pd.DataFrame(index=df.index)
    reasons = pd.Series("", index=df.index, dtype="object")

    def flag(mask: pd.Series, reason: str) -> None:
        mask = mask.fillna(False).astype(bool)
        reasons.loc[mask] = reasons.loc[mask] + reason + ";"

    for spec in contract.columns:
        raw = df[spec.name]
        raw_present = raw.notna() & (raw.astype("string").str.strip() != "")
        typed[spec.name] = _coerce(raw, spec)
        value = typed[spec.name]
        if spec.dtype != "string":
            flag(raw_present & value.isna(), f"{spec.name}:invalid_{spec.dtype}")
        if not spec.nullable:
            flag(~raw_present, f"{spec.name}:null")
        if spec.allowed is not None:
            flag(value.notna() & ~value.isin(list(spec.allowed)), f"{spec.name}:not_allowed")
        if spec.pattern is not None:
            matches = value.astype("string").str.fullmatch(spec.pattern)
            flag(value.notna() & ~matches.fillna(False).astype(bool), f"{spec.name}:bad_format")

    for rule_name, rule in contract.row_rules.items():
        flag(~rule(typed), rule_name)

    dupes = typed.duplicated(subset=list(contract.primary_key), keep="first")
    flag(dupes, "duplicate_primary_key")

    bad = reasons != ""
    rejected = df.loc[bad].astype("string").copy()
    rejected["_reject_reason"] = reasons.loc[bad].str.rstrip(";")
    return ValidationResult(
        contract.name, typed.loc[~bad].reset_index(drop=True), rejected.reset_index(drop=True)
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_schemas(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE SCHEMA IF NOT EXISTS audit")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS raw._quarantine (
            table_name VARCHAR, reject_reason VARCHAR, record JSON, loaded_at TIMESTAMP
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS audit.load_log (
            table_name VARCHAR, source_file VARCHAR, file_sha256 VARCHAR,
            rows_read BIGINT, rows_loaded BIGINT, rows_quarantined BIGINT,
            loaded_at TIMESTAMP
        )
        """
    )


def load_table(
    con: duckdb.DuckDBPyConnection,
    path: Path,
    contract: TableContract,
    max_quarantine_rate: float,
) -> ValidationResult:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    result = validate_frame(raw, contract)
    if result.quarantine_rate > max_quarantine_rate:
        raise QuarantineThresholdError(
            f"{contract.name}: {result.quarantine_rate:.1%} of rows failed validation "
            f"(limit {max_quarantine_rate:.1%})"
        )

    loaded_at = datetime.now(tz=UTC).replace(tzinfo=None)
    con.register("_valid_rows", result.valid)
    try:
        con.execute(f"CREATE OR REPLACE TABLE raw.{contract.name} AS SELECT * FROM _valid_rows")
    finally:
        con.unregister("_valid_rows")
    con.execute("DELETE FROM raw._quarantine WHERE table_name = ?", [contract.name])
    if len(result.rejected):
        records = result.rejected.drop(columns="_reject_reason")
        rows = [
            (contract.name, reason, json.dumps(rec), loaded_at)
            for reason, rec in zip(
                result.rejected["_reject_reason"].tolist(),
                records.astype(object).where(records.notna(), None).to_dict("records"),
                strict=True,
            )
        ]
        con.executemany("INSERT INTO raw._quarantine VALUES (?, ?, ?, ?)", rows)
    con.execute(
        "INSERT INTO audit.load_log VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            contract.name,
            path.name,
            _sha256(path),
            result.rows_read,
            len(result.valid),
            len(result.rejected),
            loaded_at,
        ],
    )
    logger.info(
        "Loaded %s: %d valid, %d quarantined (%.2f%%)",
        contract.name,
        len(result.valid),
        len(result.rejected),
        100 * result.quarantine_rate,
    )
    return result


def ingest_all(
    con: duckdb.DuckDBPyConnection,
    raw_dir: Path,
    max_quarantine_rate: float,
) -> dict[str, ValidationResult]:
    _ensure_schemas(con)
    results: dict[str, ValidationResult] = {}
    for name, contract in CONTRACTS.items():
        path = raw_dir / f"{name}.csv"
        if not path.is_file():
            raise FileNotFoundError(f"Expected raw extract not found: {path}")
        results[name] = load_table(con, path, contract, max_quarantine_rate)
    return results
