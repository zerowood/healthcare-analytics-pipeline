"""A small dbt-style SQL model runner for DuckDB.

Models are plain ``.sql`` files under ``sql/models/<layer>/``. The directory name is
the target schema. Models reference each other with ``{{ ref('model_name') }}`` and
raw tables with ``{{ source('raw', 'table') }}``; the runner resolves those into a
dependency graph, sorts it, and builds each model as a view or table according to the
``-- materialized: view|table`` header.

Keeping this in a few dozen lines (rather than requiring dbt) means the project runs
anywhere Python runs; the SQL is written so it ports to dbt-duckdb unchanged.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Literal

import duckdb

logger = logging.getLogger(__name__)

REF_RE = re.compile(r"\{\{\s*ref\(\s*['\"](\w+)['\"]\s*\)\s*\}\}")
SOURCE_RE = re.compile(r"\{\{\s*source\(\s*['\"](\w+)['\"]\s*,\s*['\"](\w+)['\"]\s*\)\s*\}\}")
MATERIALIZED_RE = re.compile(r"^--\s*materialized:\s*(view|table)\s*$", re.MULTILINE)
LAYER_ORDER = ("staging", "intermediate", "marts")


class ModelGraphError(ValueError):
    """Missing references or cycles in the model graph."""


@dataclass(frozen=True)
class Model:
    name: str
    schema: str
    path: Path
    sql: str
    materialized: Literal["view", "table"]
    depends_on: frozenset[str]

    @property
    def relation(self) -> str:
        return f"{self.schema}.{self.name}"


def discover_models(sql_dir: Path) -> dict[str, Model]:
    models: dict[str, Model] = {}
    for path in sorted(sql_dir.glob("*/*.sql")):
        sql = path.read_text(encoding="utf-8")
        match = MATERIALIZED_RE.search(sql)
        materialized: Literal["view", "table"] = (
            "table" if match and match.group(1) == "table" else "view"
        )
        name = path.stem
        if name in models:
            raise ModelGraphError(f"Duplicate model name '{name}' ({path})")
        models[name] = Model(
            name=name,
            schema=path.parent.name,
            path=path,
            sql=sql,
            materialized=materialized,
            depends_on=frozenset(REF_RE.findall(sql)),
        )
    if not models:
        raise ModelGraphError(f"No SQL models found under {sql_dir}")
    return models


def execution_order(models: dict[str, Model]) -> list[str]:
    for model in models.values():
        missing = model.depends_on - models.keys()
        if missing:
            raise ModelGraphError(f"{model.name} references unknown model(s): {sorted(missing)}")
    sorter = TopologicalSorter({m.name: m.depends_on for m in models.values()})
    try:
        return list(sorter.static_order())
    except CycleError as exc:
        raise ModelGraphError(f"Cycle in model graph: {exc.args[1]}") from exc


def compile_sql(model: Model, models: dict[str, Model]) -> str:
    sql = REF_RE.sub(lambda m: models[m.group(1)].relation, model.sql)
    return SOURCE_RE.sub(lambda m: f"{m.group(1)}.{m.group(2)}", sql)


def select_models(models: dict[str, Model], selector: str | None) -> set[str]:
    """Select models by name, ``+name`` (with upstream) or ``layer:<schema>``."""
    if not selector:
        return set(models)
    if selector.startswith("layer:"):
        layer = selector.split(":", 1)[1]
        return {m.name for m in models.values() if m.schema == layer}
    with_upstream = selector.startswith("+")
    name = selector.lstrip("+")
    if name not in models:
        raise ModelGraphError(f"Unknown model '{name}'")
    selected = {name}
    if with_upstream:
        stack = [name]
        while stack:
            for dep in models[stack.pop()].depends_on:
                if dep not in selected:
                    selected.add(dep)
                    stack.append(dep)
    return selected


def _drop_existing(con: duckdb.DuckDBPyConnection, model: Model) -> None:
    rows = con.execute(
        "SELECT table_type FROM information_schema.tables "
        "WHERE table_schema = ? AND table_name = ?",
        [model.schema, model.name],
    ).fetchall()
    if rows:
        row = rows[0]
        kind = "VIEW" if row[0] == "VIEW" else "TABLE"
        con.execute(f"DROP {kind} {model.relation} CASCADE")


def run_models(
    con: duckdb.DuckDBPyConnection,
    sql_dir: Path,
    selector: str | None = None,
) -> list[str]:
    """Build models in dependency order. Returns the relations built."""
    models = discover_models(sql_dir)
    selected = select_models(models, selector)
    built: list[str] = []
    for schema in {m.schema for m in models.values()}:
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    for name in execution_order(models):
        if name not in selected:
            continue
        model = models[name]
        started = time.perf_counter()
        body = compile_sql(model, models)
        # Drop whichever object type exists so a model can switch materialization.
        _drop_existing(con, model)
        con.execute(f"CREATE {model.materialized.upper()} {model.relation} AS {body}")
        rows = con.execute(f"SELECT count(*) FROM {model.relation}").fetchall()[0]
        logger.info(
            "Built %-8s %-38s %8s rows  %.2fs",
            model.materialized,
            model.relation,
            rows[0],
            time.perf_counter() - started,
        )
        built.append(model.relation)
    return built
