from __future__ import annotations

import re
from pathlib import Path

import pytest

from hcpipeline.config import ConfigError, ModelConfig, _interpolate, load_settings


def test_default_config_loads(repo_root: Path) -> None:
    settings = load_settings(repo_root / "config" / "pipeline.yaml")
    assert settings.generator.n_patients > 0
    assert settings.model.target == "readmitted_30d"


def test_env_vars_override_yaml(repo_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HCP_N_PATIENTS", "123")
    monkeypatch.setenv("HCP_WAREHOUSE_PATH", "/tmp/custom.duckdb")
    settings = load_settings(repo_root / "config" / "pipeline.yaml")
    assert settings.generator.n_patients == 123
    assert str(settings.paths.warehouse_path) == "/tmp/custom.duckdb"


def test_hcp_config_env_var_selects_file(repo_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HCP_CONFIG", str(repo_root / "config" / "pipeline.yaml"))
    assert load_settings().project_name == "healthcare-analytics-pipeline"


def test_interpolation_requires_value_or_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HCP_MISSING", raising=False)
    assert _interpolate({"a": ["${HCP_MISSING:-x}"]}) == {"a": ["x"]}
    with pytest.raises(ConfigError, match="HCP_MISSING"):
        _interpolate("${HCP_MISSING}")


def test_invalid_values_are_rejected(tmp_path: Path, repo_root: Path) -> None:
    text = (repo_root / "config" / "pipeline.yaml").read_text()
    bad = tmp_path / "bad.yaml"
    bad.write_text(re.sub(r"\$\{HCP_N_PATIENTS:-\d+\}", "-5", text))
    with pytest.raises(ConfigError, match="n_patients"):
        load_settings(bad)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "nope.yaml")


def test_protected_attributes_cannot_be_features(repo_root: Path) -> None:
    base = load_settings(repo_root / "config" / "pipeline.yaml").model.model_dump()
    base["categorical_features"] = [*base["categorical_features"], "race"]
    with pytest.raises(ValueError, match="Protected attributes"):
        ModelConfig(**base)
