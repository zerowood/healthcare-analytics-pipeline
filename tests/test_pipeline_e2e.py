"""End-to-end: run the whole DAG on a small synthetic population."""

from __future__ import annotations

import json

import duckdb
import pytest

from hcpipeline.cli import main
from hcpipeline.config import Settings
from hcpipeline.orchestrate import Pipeline, Task, build_pipeline

pytestmark = pytest.mark.slow


def test_full_pipeline_produces_warehouse_and_model(small_settings: Settings) -> None:
    run = build_pipeline().run(small_settings)
    assert run.succeeded, run.tasks

    with duckdb.connect(str(small_settings.paths.warehouse_path), read_only=True) as con:
        tables = {
            r[0]
            for r in con.execute(
                "SELECT table_schema || '.' || table_name FROM information_schema.tables"
            ).fetchall()
        }
        assert {
            "raw.encounters",
            "marts.fct_readmissions",
            "ml.readmission_scores",
            "audit.load_log",
            "audit.dq_results",
        } <= tables
        quarantined = con.execute("SELECT count(*) FROM raw._quarantine").fetchall()[0]
        assert quarantined and quarantined[0] > 0

    artifacts = small_settings.paths.artifacts_dir
    metrics = json.loads((artifacts / "metrics.json").read_text())
    assert metrics["test"]["auroc"] > 0.6  # learns real signal from the simulation
    assert (artifacts / "model_card.md").read_text().startswith("# Model card")
    assert (artifacts / "readmission_model.joblib").stat().st_size > 0
    summary = json.loads((artifacts / "run_summary.json").read_text())
    assert summary["succeeded"] is True


def test_failed_task_skips_downstream(small_settings: Settings) -> None:
    calls: list[str] = []

    def boom(_: Settings) -> None:
        calls.append("boom")
        raise RuntimeError("transient")

    pipeline = Pipeline(
        [
            Task("a", boom, retries=1, retry_delay_s=0),
            Task("b", lambda _: calls.append("b"), upstream=("a",)),
        ]
    )
    run = pipeline.run(small_settings)
    assert [t.status for t in run.tasks] == ["failed", "skipped"]
    assert run.tasks[0].attempts == 2 and calls == ["boom", "boom"]


def test_cli_show_config_and_bad_config(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["show-config"]) == 0
    assert "healthcare-analytics-pipeline" in capsys.readouterr().out
    assert main(["--config", "does/not/exist.yaml", "run"]) == 2


def test_cli_query(
    small_settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HCP_WAREHOUSE_PATH", str(small_settings.paths.warehouse_path))
    with duckdb.connect(str(small_settings.paths.warehouse_path)) as con:
        con.execute("CREATE TABLE t AS SELECT 42 AS answer")
    assert main(["query", "select answer from t"]) == 0
    assert "42" in capsys.readouterr().out
    assert main(["query", "select * from missing_table"]) == 1
