"""Declarative data quality tests, defined in YAML and compiled to SQL.

Supported tests (column level unless noted):

* ``not_null``
* ``unique``
* ``accepted_values: {values: [...]}``
* ``accepted_range: {min: x, max: y}``
* ``relationships: {to: model, field: column}``
* model level ``row_count: {min: n}``
* model level ``expression: "<boolean SQL that must hold for every row>"``

Any test may set ``severity: warn`` (log only) and ``max_failures: n`` (tolerated
failing rows). Results are written to ``audit.dq_results`` for trend reporting.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import yaml

from hcpipeline.transform import discover_models

logger = logging.getLogger(__name__)


class DataQualityError(RuntimeError):
    """One or more error-severity checks failed."""


@dataclass(frozen=True)
class CheckResult:
    model: str
    column: str | None
    test: str
    severity: str
    failures: int
    max_failures: int

    @property
    def passed(self) -> bool:
        return self.failures <= self.max_failures


def _sql_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _parse_test(spec: str | dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if isinstance(spec, str):
        return spec, {}
    if isinstance(spec, dict) and len(spec) == 1:
        name, args = next(iter(spec.items()))
        return str(name), dict(args or {})
    raise ValueError(f"Invalid test specification: {spec!r}")


def compile_check(
    relation: str,
    column: str | None,
    test: str,
    args: dict[str, Any],
    relations: dict[str, str],
) -> str:
    """Return a SQL query that yields the number of failing rows."""
    col = column or ""
    if test == "not_null":
        return f"SELECT count(*) FROM {relation} WHERE {col} IS NULL"
    if test == "unique":
        return (
            f"SELECT coalesce(sum(n - 1), 0) FROM (SELECT {col}, count(*) AS n "
            f"FROM {relation} WHERE {col} IS NOT NULL GROUP BY {col} HAVING count(*) > 1)"
        )
    if test == "accepted_values":
        values = ", ".join(_sql_literal(v) for v in args["values"])
        return (
            f"SELECT count(*) FROM {relation} WHERE {col} IS NOT NULL AND {col} NOT IN ({values})"
        )
    if test == "accepted_range":
        conds = []
        if "min" in args:
            conds.append(f"{col} < {_sql_literal(args['min'])}")
        if "max" in args:
            conds.append(f"{col} > {_sql_literal(args['max'])}")
        return f"SELECT count(*) FROM {relation} WHERE {' OR '.join(conds) or 'FALSE'}"
    if test == "relationships":
        target = relations[args["to"]]
        field = args.get("field", col)
        return (
            f"SELECT count(*) FROM {relation} AS c WHERE c.{col} IS NOT NULL AND NOT EXISTS "
            f"(SELECT 1 FROM {target} AS p WHERE p.{field} = c.{col})"
        )
    if test == "row_count":
        minimum = int(args.get("min", 1))
        return f"SELECT CASE WHEN count(*) >= {minimum} THEN 0 ELSE 1 END FROM {relation}"
    if test == "expression":
        return f"SELECT count(*) FROM {relation} WHERE NOT coalesce(({args['sql']}), FALSE)"
    raise ValueError(f"Unknown data quality test '{test}'")


def load_checks(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    models = data.get("models")
    if not isinstance(models, dict):
        raise ValueError(f"{path}: expected a top-level 'models' mapping")
    return models


def _iter_tests(model_spec: dict[str, Any]) -> list[tuple[str | None, str, dict[str, Any]]]:
    tests: list[tuple[str | None, str, dict[str, Any]]] = []
    for spec in model_spec.get("tests", []):
        name, args = _parse_test(spec)
        if name == "expression" and "sql" not in args:
            raise ValueError(f"expression test needs a 'sql' key: {spec!r}")
        tests.append((None, name, args))
    for column, col_tests in (model_spec.get("columns") or {}).items():
        for spec in col_tests:
            name, args = _parse_test(spec)
            tests.append((column, name, args))
    return tests


def run_checks(
    con: duckdb.DuckDBPyConnection,
    checks_path: Path,
    sql_dir: Path,
    *,
    raise_on_error: bool = True,
) -> list[CheckResult]:
    models = discover_models(sql_dir)
    relations = {name: m.relation for name, m in models.items()}
    results: list[CheckResult] = []
    for model_name, model_spec in load_checks(checks_path).items():
        if model_name not in relations:
            raise ValueError(f"Quality checks reference unknown model '{model_name}'")
        for column, test, args in _iter_tests(model_spec or {}):
            severity = str(args.pop("severity", "error"))
            max_failures = int(args.pop("max_failures", 0))
            query = compile_check(relations[model_name], column, test, args, relations)
            value = con.execute(query).fetchall()[0][0]
            failures = int(value) if value is not None else 0
            label = test if test != "expression" else f"expression[{args['sql']}]"
            result = CheckResult(model_name, column, label, severity, failures, max_failures)
            results.append(result)
            if not result.passed:
                log = logger.error if severity == "error" else logger.warning
                log(
                    "DQ %s: %s.%s %s -> %d failing rows",
                    severity.upper(),
                    model_name,
                    column or "*",
                    label,
                    failures,
                )

    _persist(con, results)
    errors = [r for r in results if not r.passed and r.severity == "error"]
    warns = [r for r in results if not r.passed and r.severity != "error"]
    logger.info(
        "Data quality: %d checks, %d errors, %d warnings", len(results), len(errors), len(warns)
    )
    if errors and raise_on_error:
        raise DataQualityError(f"{len(errors)} data quality check(s) failed")
    return results


def _persist(con: duckdb.DuckDBPyConnection, results: list[CheckResult]) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS audit")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS audit.dq_results (
            run_at TIMESTAMP, model VARCHAR, column_name VARCHAR, test VARCHAR,
            severity VARCHAR, failures BIGINT, max_failures BIGINT, passed BOOLEAN
        )
        """
    )
    run_at = datetime.now(tz=UTC).replace(tzinfo=None)
    con.executemany(
        "INSERT INTO audit.dq_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (run_at, r.model, r.column, r.test, r.severity, r.failures, r.max_failures, r.passed)
            for r in results
        ],
    )
