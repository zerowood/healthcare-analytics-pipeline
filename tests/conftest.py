from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pytest

from hcpipeline.config import (
    GeneratorConfig,
    IngestionConfig,
    ModelConfig,
    PathsConfig,
    Settings,
    load_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def small_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Settings pointing at a temp directory with a small synthetic population."""
    monkeypatch.chdir(REPO_ROOT)
    base = load_settings(REPO_ROOT / "config" / "pipeline.yaml")
    return Settings(
        project_name="test",
        environment="test",
        log_level="WARNING",
        paths=PathsConfig(
            raw_dir=tmp_path / "raw",
            warehouse_path=tmp_path / "warehouse.duckdb",
            artifacts_dir=tmp_path / "artifacts",
            sql_dir=REPO_ROOT / "sql" / "models",
            quality_checks=REPO_ROOT / "config" / "quality_checks.yaml",
        ),
        generator=GeneratorConfig(
            seed=7,
            n_patients=1500,
            n_facilities=5,
            start_date=date(2021, 1, 1),
            end_date=date(2025, 12, 31),
            dirty_row_rate=0.01,
        ),
        ingestion=IngestionConfig(max_quarantine_rate=0.05),
        model=ModelConfig(**(base.model.model_dump() | {"min_group_size": 20})),
    )


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect(":memory:")
    yield connection
    connection.close()
