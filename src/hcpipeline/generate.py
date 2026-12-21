"""Synthetic EHR data generator.

Produces Synthea-style CSV extracts (patients, facilities, encounters, conditions)
for fictional people. No real patient data is used or required. The generator is
deterministic for a given seed, so every run of the pipeline is reproducible.

Readmission risk is built into the simulation (age, comorbidity burden, length of
stay, discharge disposition, prior utilization) so the downstream model has a
realistic but known signal to learn. The 30-day readmission *label* is not written
by the generator: it is derived later in SQL from the encounter history, the same
way it would be computed from a real claims or EHR feed.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from hcpipeline.config import GeneratorConfig

logger = logging.getLogger(__name__)

# ICD-10-CM codes used in the simulation (public code set).
ICD10: dict[str, str] = {
    "E11.9": "Type 2 diabetes mellitus without complications",
    "I50.9": "Heart failure, unspecified",
    "J44.9": "Chronic obstructive pulmonary disease, unspecified",
    "N18.3": "Chronic kidney disease, stage 3",
    "I10": "Essential (primary) hypertension",
    "F32.9": "Major depressive disorder, single episode, unspecified",
    "J18.9": "Pneumonia, unspecified organism",
    "A41.9": "Sepsis, unspecified organism",
    "I21.4": "Non-ST elevation myocardial infarction",
    "N39.0": "Urinary tract infection, site not specified",
    "K35.80": "Unspecified acute appendicitis",
    "S72.001A": "Fracture of unspecified part of neck of right femur, initial encounter",
    "R07.9": "Chest pain, unspecified",
    "Z00.00": "Encounter for general adult medical examination without abnormal findings",
}

# chronic code -> (base log-odds, log-odds per year of age above 40)
CHRONIC: dict[str, tuple[float, float]] = {
    "I10": (-1.4, 0.055),
    "E11.9": (-2.2, 0.040),
    "I50.9": (-4.2, 0.065),
    "J44.9": (-3.6, 0.050),
    "N18.3": (-4.0, 0.060),
    "F32.9": (-2.0, 0.000),
}

ACUTE_ADMIT_DX: list[str] = [
    "J18.9",
    "A41.9",
    "I21.4",
    "N39.0",
    "K35.80",
    "S72.001A",
    "I50.9",
    "J44.9",
]
ACUTE_ADMIT_WEIGHTS = np.array([0.20, 0.14, 0.12, 0.12, 0.08, 0.08, 0.16, 0.10])

DISPOSITIONS = ["home", "home_health", "skilled_nursing", "left_ama", "expired"]
RACES = ["White", "Black", "Asian", "American Indian or Alaska Native", "Other"]
RACE_WEIGHTS = [0.62, 0.19, 0.07, 0.01, 0.11]
VA_ZIP3 = [
    "220",
    "221",
    "222",
    "223",
    "224",
    "226",
    "228",
    "229",
    "230",
    "231",
    "232",
    "233",
    "234",
    "235",
    "236",
    "237",
    "238",
    "239",
    "240",
    "241",
    "244",
    "245",
]


@dataclass
class _Patient:
    patient_id: str
    birth_date: date
    sex: str
    race: str
    ethnicity: str
    zip3: str
    payer: str
    frailty: float
    chronic_onsets: dict[str, date] = field(default_factory=dict)


@dataclass
class _Encounter:
    encounter_id: str
    patient_id: str
    facility_id: str
    encounter_class: str
    start_ts: datetime
    end_ts: datetime
    primary_dx_code: str | None
    discharge_disposition: str | None
    payer: str

    @property
    def length_of_stay_days(self) -> float:
        return (self.end_ts - self.start_ts).total_seconds() / 86400


@dataclass
class SyntheticDataset:
    patients: pd.DataFrame
    facilities: pd.DataFrame
    encounters: pd.DataFrame
    conditions: pd.DataFrame

    def tables(self) -> dict[str, pd.DataFrame]:
        return {
            "patients": self.patients,
            "facilities": self.facilities,
            "encounters": self.encounters,
            "conditions": self.conditions,
        }


def _sigmoid(x: float) -> float:
    return float(1.0 / (1.0 + np.exp(-x)))


def _age_on(birth: date, on: date) -> int:
    return on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))


class SyntheticEHRGenerator:
    """Generates a reproducible synthetic EHR extract."""

    def __init__(self, cfg: GeneratorConfig) -> None:
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.seed)
        self.start = cfg.start_date
        self.end = cfg.end_date
        self.span_days = (self.end - self.start).days
        self._enc_seq = 0
        self._cond_seq = 0

    # ------------------------------------------------------------------ helpers
    def _random_date(self, lo: date, hi: date) -> date:
        span = max((hi - lo).days, 0)
        return lo + timedelta(days=int(self.rng.integers(0, span + 1)))

    def _random_ts(self, day: date, hour_lo: int = 0, hour_hi: int = 23) -> datetime:
        return datetime(day.year, day.month, day.day) + timedelta(
            hours=int(self.rng.integers(hour_lo, hour_hi + 1)),
            minutes=int(self.rng.integers(0, 60)),
        )

    def _next_encounter_id(self) -> str:
        self._enc_seq += 1
        return f"enc-{self._enc_seq:08d}"

    def _next_condition_id(self) -> str:
        self._cond_seq += 1
        return f"cnd-{self._cond_seq:08d}"

    # --------------------------------------------------------------- facilities
    def _facilities(self) -> pd.DataFrame:
        n = self.cfg.n_facilities
        kinds = self.rng.choice(
            ["Academic Medical Center", "Community Hospital", "Critical Access Hospital"],
            size=n,
            p=[0.25, 0.6, 0.15],
        )
        beds = {
            "Academic Medical Center": (400, 900),
            "Community Hospital": (80, 350),
            "Critical Access Hospital": (10, 25),
        }
        rows = []
        for i, kind in enumerate(kinds, start=1):
            lo, hi = beds[str(kind)]
            rows.append(
                {
                    "facility_id": f"FAC{i:03d}",
                    "facility_name": f"Synthetic {kind} {chr(64 + i) if i <= 26 else i}",
                    "facility_type": str(kind),
                    "state": "VA",
                    "zip3": str(self.rng.choice(VA_ZIP3)),
                    "bed_count": int(self.rng.integers(lo, hi + 1)),
                }
            )
        return pd.DataFrame(rows)

    # ----------------------------------------------------------------- patients
    def _patient(self, idx: int) -> _Patient:
        # Skew toward older adults, as in an inpatient population.
        age = int(np.clip(self.rng.gamma(shape=6.0, scale=9.0), 18, 100))
        birth = self.start - timedelta(days=age * 365 + int(self.rng.integers(0, 365)))
        sex = str(self.rng.choice(["F", "M"], p=[0.52, 0.48]))
        race = str(self.rng.choice(RACES, p=RACE_WEIGHTS))
        ethnicity = str(
            self.rng.choice(["Hispanic or Latino", "Not Hispanic or Latino"], p=[0.11, 0.89])
        )
        if age >= 65:
            payer = str(
                self.rng.choice(
                    ["Medicare", "Medicaid", "Commercial", "Self-pay"], p=[0.82, 0.08, 0.08, 0.02]
                )
            )
        else:
            payer = str(
                self.rng.choice(
                    ["Medicare", "Medicaid", "Commercial", "Self-pay"], p=[0.05, 0.22, 0.63, 0.10]
                )
            )
        patient = _Patient(
            patient_id=f"pat-{idx:07d}",
            birth_date=birth,
            sex=sex,
            race=race,
            ethnicity=ethnicity,
            zip3=str(self.rng.choice(VA_ZIP3)),
            payer=payer,
            frailty=float(self.rng.normal(0.0, 0.5)),
        )
        lookback = self.start - timedelta(days=5 * 365)
        for code, (base, slope) in CHRONIC.items():
            p = _sigmoid(base + slope * max(age - 40, 0) + 0.5 * patient.frailty)
            if self.rng.random() < p:
                patient.chronic_onsets[code] = self._random_date(lookback, self.end)
        return patient

    # --------------------------------------------------------------- encounters
    def _admit_risk_logit(
        self,
        p: _Patient,
        stay: _Encounter,
        prior_ip: int,
        facility_effect: float,
    ) -> float:
        admit = stay.start_ts.date()
        age = _age_on(p.birth_date, admit)
        n_chronic = sum(1 for d in p.chronic_onsets.values() if d <= admit)
        disposition_effect = {"skilled_nursing": 0.55, "left_ama": 0.95, "home_health": 0.25}
        return (
            -3.6
            + 0.32 * n_chronic
            + 0.018 * (age - 60)
            + 0.09 * min(stay.length_of_stay_days, 15)
            + disposition_effect.get(stay.discharge_disposition or "", 0.0)
            + 0.35 * min(prior_ip, 4)
            + (0.30 if p.payer == "Medicaid" else 0.0)
            + 0.6 * p.frailty
            + facility_effect
        )

    def _inpatient_stay(
        self, p: _Patient, admit_day: date, facility_id: str, dx: str, is_readmit: bool
    ) -> _Encounter:
        age = _age_on(p.birth_date, admit_day)
        los = float(np.clip(self.rng.gamma(2.0, 1.6 + 0.02 * max(age - 50, 0)), 1, 30))
        start_ts = self._random_ts(admit_day)
        p_snf = _sigmoid(-3.0 + 0.05 * (age - 60) + 0.1 * los)
        p_dead = 0.012 + 0.0004 * max(age - 60, 0) + (0.01 if is_readmit else 0)
        p_ama, p_hh = 0.025, 0.18
        p_home = max(1.0 - p_snf - p_dead - p_ama - p_hh, 0.05)
        probs = np.array([p_home, p_hh, p_snf, p_ama, p_dead])
        return _Encounter(
            encounter_id=self._next_encounter_id(),
            patient_id=p.patient_id,
            facility_id=facility_id,
            encounter_class="inpatient",
            start_ts=start_ts,
            end_ts=start_ts + timedelta(hours=los * 24),
            primary_dx_code=dx,
            discharge_disposition=str(self.rng.choice(DISPOSITIONS, p=probs / probs.sum())),
            payer=p.payer,
        )

    def _patient_encounters(
        self, p: _Patient, facility_ids: list[str], facility_effects: dict[str, float]
    ) -> list[_Encounter]:
        encounters: list[_Encounter] = []
        home_facility = str(self.rng.choice(facility_ids))
        n_chronic = len(p.chronic_onsets)
        age0 = _age_on(p.birth_date, self.start)
        years = self.span_days / 365.25

        # Ambulatory visits: wellness plus chronic-disease follow-ups.
        for _ in range(int(self.rng.poisson((1.2 + 0.8 * n_chronic) * years))):
            day = self._random_date(self.start, self.end)
            active = [c for c, d in p.chronic_onsets.items() if d <= day]
            dx = str(self.rng.choice(active)) if active and self.rng.random() < 0.7 else "Z00.00"
            start_ts = self._random_ts(day, 8, 16)
            encounters.append(
                _Encounter(
                    self._next_encounter_id(),
                    p.patient_id,
                    home_facility,
                    "ambulatory",
                    start_ts,
                    start_ts + timedelta(minutes=30),
                    dx,
                    None,
                    p.payer,
                )
            )

        # Emergency department visits.
        ed_rate = (0.15 + 0.08 * n_chronic + 0.4 * max(p.frailty, 0)) * years
        for _ in range(int(self.rng.poisson(ed_rate))):
            day = self._random_date(self.start, self.end)
            start_ts = self._random_ts(day)
            encounters.append(
                _Encounter(
                    self._next_encounter_id(),
                    p.patient_id,
                    home_facility,
                    "emergency",
                    start_ts,
                    start_ts + timedelta(hours=float(self.rng.uniform(2, 9))),
                    str(self.rng.choice(["R07.9", "N39.0", "J18.9", "S72.001A"])),
                    "home",
                    p.payer,
                )
            )

        # Index admissions, each of which may trigger a chain of readmissions.
        ip_rate = (
            0.03 + 0.05 * n_chronic + 0.002 * max(age0 - 50, 0) + 0.08 * max(p.frailty, 0)
        ) * years
        queue: list[tuple[date, bool]] = [
            (self._random_date(self.start, self.end), False)
            for _ in range(int(self.rng.poisson(ip_rate)))
        ]
        inpatient: list[_Encounter] = []
        while queue:
            queue.sort()
            admit_day, is_readmit = queue.pop(0)
            if admit_day > self.end:
                continue
            if inpatient and admit_day <= inpatient[-1].end_ts.date():
                continue  # a patient cannot be admitted while still in hospital
            facility_id = (
                home_facility if self.rng.random() < 0.8 else str(self.rng.choice(facility_ids))
            )
            active = [c for c, d in p.chronic_onsets.items() if d <= admit_day]
            if active and self.rng.random() < 0.35:
                exacerbations = [c for c in active if c in ("I50.9", "J44.9")]
                dx = str(self.rng.choice(exacerbations or active))
            else:
                dx = str(self.rng.choice(ACUTE_ADMIT_DX, p=ACUTE_ADMIT_WEIGHTS))
            stay = self._inpatient_stay(p, admit_day, facility_id, dx, is_readmit)
            prior_ip = sum(1 for s in inpatient if 0 < (admit_day - s.start_ts.date()).days <= 365)
            inpatient.append(stay)
            if stay.discharge_disposition == "expired":
                break
            logit = self._admit_risk_logit(p, stay, prior_ip, facility_effects[facility_id])
            if self.rng.random() < _sigmoid(logit):
                # Readmissions cluster in the first two weeks after discharge.
                gap = int(np.clip(self.rng.exponential(9.0), 1, 30))
                queue.append((stay.end_ts.date() + timedelta(days=gap), True))
        encounters.extend(inpatient)

        deaths = [e.end_ts for e in inpatient if e.discharge_disposition == "expired"]
        if deaths:
            encounters = [e for e in encounters if e.start_ts <= deaths[0]]
        return [e for e in encounters if e.start_ts.date() <= self.end]

    # ---------------------------------------------------------------- dirtiness
    def _inject_dirty_rows(self, ds: SyntheticDataset) -> SyntheticDataset:
        """Corrupt a small share of rows so the validation layer has work to do."""
        rate = self.cfg.dirty_row_rate
        if rate <= 0:
            return ds
        enc = ds.encounters.copy()
        enc["start_ts"] = enc["start_ts"].astype(object)
        enc["end_ts"] = enc["end_ts"].astype(object)
        n_bad = max(int(len(enc) * rate), 1)
        idx = self.rng.choice(enc.index.to_numpy(), size=n_bad, replace=False)
        kinds = self.rng.integers(0, 4, size=n_bad)
        for i, kind in zip(idx, kinds, strict=True):
            if kind == 0:
                enc.at[i, "patient_id"] = None
            elif kind == 1:
                start = pd.Timestamp(enc.at[i, "start_ts"])  # type: ignore[arg-type]
                enc.at[i, "end_ts"] = start - pd.Timedelta(hours=5)
            elif kind == 2:
                enc.at[i, "encounter_class"] = "telepathy"
            else:
                enc.at[i, "start_ts"] = "not-a-timestamp"
        dupes = enc.sample(n=max(n_bad // 4, 1), random_state=self.cfg.seed)
        enc = pd.concat([enc, dupes], ignore_index=True)

        pats = ds.patients.copy()
        pats["birth_date"] = pats["birth_date"].astype(object)
        n_bad_p = max(int(len(pats) * rate / 2), 1)
        for i in self.rng.choice(pats.index.to_numpy(), size=n_bad_p, replace=False):
            pats.at[i, "birth_date"] = date(2099, 1, 1)
        return SyntheticDataset(pats, ds.facilities, enc, ds.conditions)

    # --------------------------------------------------------------------- main
    def generate(self) -> SyntheticDataset:
        facilities = self._facilities()
        facility_ids = facilities["facility_id"].tolist()
        facility_effects = {fid: float(self.rng.normal(0.0, 0.25)) for fid in facility_ids}
        patient_rows: list[dict[str, object]] = []
        encounters: list[_Encounter] = []
        condition_rows: list[dict[str, object]] = []

        for i in range(1, self.cfg.n_patients + 1):
            p = self._patient(i)
            patient_rows.append(
                {
                    "patient_id": p.patient_id,
                    "birth_date": p.birth_date,
                    "sex": p.sex,
                    "race": p.race,
                    "ethnicity": p.ethnicity,
                    "zip3": p.zip3,
                    "payer": p.payer,
                }
            )
            encounters.extend(self._patient_encounters(p, facility_ids, facility_effects))
            for code, onset in p.chronic_onsets.items():
                condition_rows.append(self._condition(p.patient_id, code, onset))

        encounters.sort(key=lambda e: (e.start_ts, e.encounter_id))
        # Acute diagnoses from inpatient stays are recorded as conditions too.
        for e in encounters:
            if e.encounter_class == "inpatient" and e.primary_dx_code:
                condition_rows.append(
                    self._condition(e.patient_id, e.primary_dx_code, e.start_ts.date())
                )

        ds = SyntheticDataset(
            patients=pd.DataFrame(patient_rows),
            facilities=facilities,
            encounters=pd.DataFrame([asdict(e) for e in encounters]),
            conditions=pd.DataFrame(condition_rows),
        )
        ds = self._inject_dirty_rows(ds)
        logger.info(
            "Generated synthetic dataset",
            extra={name: len(df) for name, df in ds.tables().items()},
        )
        return ds

    def _condition(self, patient_id: str, code: str, onset: date) -> dict[str, object]:
        return {
            "condition_id": self._next_condition_id(),
            "patient_id": patient_id,
            "code": code,
            "description": ICD10[code],
            "onset_date": onset,
        }


def write_dataset(ds: SyntheticDataset, raw_dir: Path) -> dict[str, Path]:
    """Write each table as ``<raw_dir>/<table>.csv`` and return the paths."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for name, df in ds.tables().items():
        path = raw_dir / f"{name}.csv"
        df.to_csv(path, index=False)
        paths[name] = path
    return paths


def generate_to_disk(cfg: GeneratorConfig, raw_dir: Path) -> dict[str, Path]:
    ds = SyntheticEHRGenerator(cfg).generate()
    paths = write_dataset(ds, raw_dir)
    logger.info("Wrote raw extracts to %s", raw_dir)
    return paths
