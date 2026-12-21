from __future__ import annotations

from datetime import date

import pandas as pd

from hcpipeline.config import GeneratorConfig
from hcpipeline.generate import SyntheticEHRGenerator


def _cfg(**overrides: object) -> GeneratorConfig:
    params: dict[str, object] = {
        "seed": 1,
        "n_patients": 300,
        "n_facilities": 3,
        "start_date": date(2022, 1, 1),
        "end_date": date(2024, 12, 31),
        "dirty_row_rate": 0.0,
    }
    params.update(overrides)
    return GeneratorConfig(**params)  # type: ignore[arg-type]


def test_generator_is_deterministic() -> None:
    a = SyntheticEHRGenerator(_cfg()).generate()
    b = SyntheticEHRGenerator(_cfg()).generate()
    for name in a.tables():
        pd.testing.assert_frame_equal(a.tables()[name], b.tables()[name])


def test_different_seeds_differ() -> None:
    a = SyntheticEHRGenerator(_cfg(seed=1)).generate()
    b = SyntheticEHRGenerator(_cfg(seed=2)).generate()
    assert not a.encounters.equals(b.encounters)


def test_no_direct_identifiers() -> None:
    ds = SyntheticEHRGenerator(_cfg()).generate()
    forbidden = {
        "name",
        "first_name",
        "last_name",
        "ssn",
        "address",
        "phone",
        "email",
        "mrn",
        "zip",
        "zip5",
    }
    for df in ds.tables().values():
        assert forbidden.isdisjoint(c.lower() for c in df.columns)
    assert ds.patients["zip3"].str.fullmatch(r"\d{3}").all()


def test_encounters_within_window_and_clean() -> None:
    cfg = _cfg()
    ds = SyntheticEHRGenerator(cfg).generate()
    enc = ds.encounters
    assert pd.to_datetime(enc["start_ts"]).dt.date.max() <= cfg.end_date
    assert (pd.to_datetime(enc["end_ts"]) >= pd.to_datetime(enc["start_ts"])).all()
    assert enc["encounter_id"].is_unique
    assert set(enc["patient_id"]) <= set(ds.patients["patient_id"])


def test_inpatient_stays_do_not_overlap() -> None:
    enc = SyntheticEHRGenerator(_cfg(n_patients=800)).generate().encounters
    ip = enc[enc["encounter_class"] == "inpatient"].sort_values(["patient_id", "start_ts"])
    prev_end = ip.groupby("patient_id")["end_ts"].shift()
    assert (prev_end.isna() | (ip["start_ts"] > prev_end)).all()


def test_dirty_rows_are_injected() -> None:
    clean = SyntheticEHRGenerator(_cfg()).generate()
    dirty = SyntheticEHRGenerator(_cfg(dirty_row_rate=0.05)).generate()
    assert len(dirty.encounters) > len(clean.encounters)  # duplicates added
    assert dirty.encounters["patient_id"].isna().any()
