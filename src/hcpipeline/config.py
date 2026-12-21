"""Typed, validated configuration loaded from YAML with environment-variable interpolation.

Values in the YAML file may reference environment variables as ``${VAR}`` or
``${VAR:-default}``. Nothing environment-specific is hardcoded in the code base.
"""

from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_CONFIG_PATH = Path("config/pipeline.yaml")
CONFIG_ENV_VAR = "HCP_CONFIG"

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


class ConfigError(ValueError):
    """Raised when configuration cannot be loaded or is invalid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PathsConfig(_Strict):
    raw_dir: Path
    warehouse_path: Path
    artifacts_dir: Path
    sql_dir: Path
    quality_checks: Path


class GeneratorConfig(_Strict):
    seed: int = 42
    n_patients: int = Field(default=5000, gt=0)
    n_facilities: int = Field(default=8, gt=0, le=50)
    start_date: date
    end_date: date
    dirty_row_rate: float = Field(default=0.01, ge=0.0, le=0.2)

    @model_validator(mode="after")
    def _check_dates(self) -> GeneratorConfig:
        if self.end_date <= self.start_date:
            raise ValueError("generator.end_date must be after generator.start_date")
        return self


class IngestionConfig(_Strict):
    max_quarantine_rate: float = Field(default=0.05, ge=0.0, le=1.0)


class ModelConfig(_Strict):
    target: str = "readmitted_30d"
    test_start_date: date
    validation_fraction: float = Field(default=0.2, gt=0.0, lt=0.5)
    random_state: int = 42
    alert_top_pct: float = Field(default=0.2, gt=0.0, lt=1.0)
    candidates: list[Literal["logistic_regression", "gradient_boosting"]]
    numeric_features: list[str]
    categorical_features: list[str]
    fairness_attributes: list[str]
    min_group_size: int = Field(default=50, gt=0)

    @model_validator(mode="after")
    def _check_features(self) -> ModelConfig:
        protected = {"sex", "race", "ethnicity"}
        used = set(self.numeric_features) | set(self.categorical_features)
        leaked = sorted(protected & used)
        if leaked:
            raise ValueError(
                f"Protected attributes {leaked} must not be model features; "
                "list them under fairness_attributes instead."
            )
        if not self.candidates:
            raise ValueError("model.candidates must not be empty")
        return self


class Settings(_Strict):
    project_name: str
    environment: str = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    paths: PathsConfig
    generator: GeneratorConfig
    ingestion: IngestionConfig
    model: ModelConfig


def _interpolate(value: Any) -> Any:
    """Recursively substitute ``${VAR}`` / ``${VAR:-default}`` in strings."""
    if isinstance(value, str):

        def _replace(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            env_value = os.environ.get(name)
            if env_value is not None and env_value != "":
                return env_value
            if default is not None:
                return default
            raise ConfigError(f"Environment variable '{name}' is not set and has no default")

        return _ENV_PATTERN.sub(_replace, value)
    if isinstance(value, dict):
        return {key: _interpolate(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_interpolate(item) for item in value]
    return value


def load_settings(path: str | Path | None = None) -> Settings:
    """Load settings from ``path``, ``$HCP_CONFIG`` or ``config/pipeline.yaml``."""
    config_path = Path(path or os.environ.get(CONFIG_ENV_VAR) or DEFAULT_CONFIG_PATH)
    if not config_path.is_file():
        raise ConfigError(f"Config file not found: {config_path}")
    with config_path.open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"Config file {config_path} must contain a mapping at the top level")
    try:
        return Settings.model_validate(_interpolate(raw))
    except ValueError as exc:
        raise ConfigError(f"Invalid configuration in {config_path}: {exc}") from exc
