"""Data contracts for raw extracts: expected columns, types, and row-level rules.

The ingestion layer enforces these before anything reaches the warehouse. Rows that
break a contract are quarantined with a reason instead of silently dropped.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

DType = Literal["string", "int", "float", "date", "timestamp"]
RowRule = Callable[[pd.DataFrame], "pd.Series[bool]"]


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    dtype: DType = "string"
    nullable: bool = True
    allowed: frozenset[str] | None = None
    pattern: str | None = None


@dataclass(frozen=True)
class TableContract:
    name: str
    columns: tuple[ColumnSpec, ...]
    primary_key: tuple[str, ...]
    row_rules: dict[str, RowRule] = field(default_factory=dict)

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


def _not_future(col: str) -> RowRule:
    def rule(df: pd.DataFrame) -> pd.Series[bool]:
        today = pd.Timestamp.today().normalize()
        return df[col].isna() | (df[col] <= today)

    return rule


def _end_after_start(df: pd.DataFrame) -> pd.Series[bool]:
    return df["end_ts"].isna() | df["start_ts"].isna() | (df["end_ts"] >= df["start_ts"])


ENCOUNTER_CLASSES = frozenset({"ambulatory", "emergency", "inpatient", "outpatient"})
DISPOSITIONS = frozenset({"home", "home_health", "skilled_nursing", "left_ama", "expired"})

CONTRACTS: dict[str, TableContract] = {
    "patients": TableContract(
        name="patients",
        columns=(
            ColumnSpec("patient_id", nullable=False, pattern=r"^pat-\d{7}$"),
            ColumnSpec("birth_date", "date", nullable=False),
            ColumnSpec("sex", nullable=False, allowed=frozenset({"F", "M"})),
            ColumnSpec("race"),
            ColumnSpec("ethnicity"),
            ColumnSpec("zip3", pattern=r"^\d{3}$"),
            ColumnSpec(
                "payer", allowed=frozenset({"Medicare", "Medicaid", "Commercial", "Self-pay"})
            ),
        ),
        primary_key=("patient_id",),
        row_rules={"birth_date_in_future": _not_future("birth_date")},
    ),
    "facilities": TableContract(
        name="facilities",
        columns=(
            ColumnSpec("facility_id", nullable=False, pattern=r"^FAC\d{3}$"),
            ColumnSpec("facility_name", nullable=False),
            ColumnSpec("facility_type"),
            ColumnSpec("state", pattern=r"^[A-Z]{2}$"),
            ColumnSpec("zip3", pattern=r"^\d{3}$"),
            ColumnSpec("bed_count", "int"),
        ),
        primary_key=("facility_id",),
    ),
    "encounters": TableContract(
        name="encounters",
        columns=(
            ColumnSpec("encounter_id", nullable=False),
            ColumnSpec("patient_id", nullable=False),
            ColumnSpec("facility_id", nullable=False),
            ColumnSpec("encounter_class", nullable=False, allowed=ENCOUNTER_CLASSES),
            ColumnSpec("start_ts", "timestamp", nullable=False),
            ColumnSpec("end_ts", "timestamp", nullable=False),
            ColumnSpec("primary_dx_code", pattern=r"^[A-Z]\d{2}(\.[0-9A-Z]{1,4})?$"),
            ColumnSpec("discharge_disposition", allowed=DISPOSITIONS),
            ColumnSpec("payer"),
        ),
        primary_key=("encounter_id",),
        row_rules={"end_before_start": _end_after_start},
    ),
    "conditions": TableContract(
        name="conditions",
        columns=(
            ColumnSpec("condition_id", nullable=False),
            ColumnSpec("patient_id", nullable=False),
            ColumnSpec("code", nullable=False, pattern=r"^[A-Z]\d{2}(\.[0-9A-Z]{1,4})?$"),
            ColumnSpec("description"),
            ColumnSpec("onset_date", "date"),
        ),
        primary_key=("condition_id",),
    ),
}
