"""Lightweight DAG orchestration for the pipeline.

Each task declares its upstream dependencies, a retry policy and a callable. The
runner executes tasks in dependency order, retries transient failures, skips
downstream tasks when something fails, and writes a JSON run summary. The same task
functions are wired into an Airflow DAG in ``orchestration/airflow/dags``.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any, Literal

import duckdb

from hcpipeline.config import Settings
from hcpipeline.generate import generate_to_disk
from hcpipeline.ingest import ingest_all
from hcpipeline.ml.train import train_and_evaluate
from hcpipeline.quality import run_checks
from hcpipeline.transform import run_models

logger = logging.getLogger(__name__)

Status = Literal["success", "failed", "skipped"]


@dataclass(frozen=True)
class Task:
    name: str
    fn: Callable[[Settings], Any]
    upstream: tuple[str, ...] = ()
    retries: int = 0
    retry_delay_s: float = 1.0


@dataclass
class TaskRun:
    name: str
    status: Status
    attempts: int = 0
    duration_s: float = 0.0
    error: str | None = None


@dataclass
class PipelineRun:
    run_id: str
    started_at: str
    tasks: list[TaskRun] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return all(t.status == "success" for t in self.tasks)


class Pipeline:
    def __init__(self, tasks: list[Task]) -> None:
        self.tasks = {t.name: t for t in tasks}
        for task in tasks:
            unknown = set(task.upstream) - self.tasks.keys()
            if unknown:
                raise ValueError(f"Task {task.name} depends on unknown task(s) {sorted(unknown)}")
        self.order = list(
            TopologicalSorter({t.name: set(t.upstream) for t in tasks}).static_order()
        )

    def run(self, settings: Settings, only: list[str] | None = None) -> PipelineRun:
        run = PipelineRun(
            run_id=uuid.uuid4().hex[:12],
            started_at=datetime.now(tz=UTC).isoformat(timespec="seconds"),
        )
        failed: set[str] = set()
        selected = set(only) if only else set(self.order)
        for name in self.order:
            if name not in selected:
                continue
            task = self.tasks[name]
            if failed & set(task.upstream):
                run.tasks.append(TaskRun(name, "skipped"))
                failed.add(name)
                logger.warning("Skipping %s: an upstream task failed", name)
                continue
            run.tasks.append(self._run_task(task, settings))
            if run.tasks[-1].status == "failed":
                failed.add(name)
        self._write_summary(run, settings.paths.artifacts_dir)
        return run

    @staticmethod
    def _run_task(task: Task, settings: Settings) -> TaskRun:
        started = time.perf_counter()
        for attempt in range(1, task.retries + 2):
            try:
                logger.info("Task %s started (attempt %d)", task.name, attempt)
                task.fn(settings)
                duration = time.perf_counter() - started
                logger.info("Task %s succeeded in %.1fs", task.name, duration)
                return TaskRun(task.name, "success", attempt, round(duration, 2))
            except Exception as exc:
                logger.exception("Task %s failed on attempt %d", task.name, attempt)
                if attempt > task.retries:
                    return TaskRun(
                        task.name,
                        "failed",
                        attempt,
                        round(time.perf_counter() - started, 2),
                        repr(exc),
                    )
                time.sleep(task.retry_delay_s)
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _write_summary(run: PipelineRun, artifacts_dir: Path) -> None:
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        payload = asdict(run) | {"succeeded": run.succeeded}
        (artifacts_dir / "run_summary.json").write_text(json.dumps(payload, indent=2))


# --------------------------------------------------------------------------- tasks
def _connect(settings: Settings) -> duckdb.DuckDBPyConnection:
    settings.paths.warehouse_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(settings.paths.warehouse_path))


def task_generate(settings: Settings) -> None:
    generate_to_disk(settings.generator, settings.paths.raw_dir)


def task_ingest(settings: Settings) -> None:
    with _connect(settings) as con:
        ingest_all(con, settings.paths.raw_dir, settings.ingestion.max_quarantine_rate)


def task_transform(settings: Settings) -> None:
    with _connect(settings) as con:
        run_models(con, settings.paths.sql_dir)


def task_quality(settings: Settings) -> None:
    with _connect(settings) as con:
        run_checks(con, settings.paths.quality_checks, settings.paths.sql_dir)


def task_train(settings: Settings) -> None:
    with _connect(settings) as con:
        train_and_evaluate(con, settings.model, settings.paths.artifacts_dir)


def build_pipeline() -> Pipeline:
    return Pipeline(
        [
            Task("generate", task_generate),
            Task("ingest", task_ingest, upstream=("generate",), retries=2),
            Task("transform", task_transform, upstream=("ingest",)),
            Task("quality", task_quality, upstream=("transform",)),
            Task("train", task_train, upstream=("quality",)),
        ]
    )
