from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from hcpipeline.quality import DataQualityError, compile_check, run_checks


@pytest.fixture
def dq_project(tmp_path: Path, con: duckdb.DuckDBPyConnection) -> tuple[Path, Path]:
    sql_dir = tmp_path / "models"
    (sql_dir / "marts").mkdir(parents=True)
    (sql_dir / "marts" / "people.sql").write_text("select 1")
    (sql_dir / "marts" / "visits.sql").write_text("select 1")
    con.execute("CREATE SCHEMA marts")
    con.execute(
        "CREATE TABLE marts.people AS SELECT * FROM (VALUES (1, 'F', 30), "
        "(2, 'M', 40), (2, 'X', 200), (NULL, 'F', 50)) t(id, sex, age)"
    )
    con.execute("CREATE TABLE marts.visits AS SELECT * FROM (VALUES (1), (9)) t(person_id)")
    return sql_dir, tmp_path / "checks.yaml"


def _write_checks(path: Path, body: str) -> Path:
    path.write_text(body)
    return path


def test_each_test_type_counts_failures(
    dq_project: tuple[Path, Path], con: duckdb.DuckDBPyConnection
) -> None:
    sql_dir, checks = dq_project
    _write_checks(
        checks,
        """
models:
  people:
    tests:
      - row_count: {min: 10}
      - expression: {sql: "age < 150"}
    columns:
      id: [not_null, unique]
      sex:
        - accepted_values: {values: [F, M]}
      age:
        - accepted_range: {min: 0, max: 120}
  visits:
    columns:
      person_id:
        - relationships: {to: people, field: id}
""",
    )
    results = run_checks(con, checks, sql_dir, raise_on_error=False)
    failures = {(r.model, r.column, r.test.split("[")[0]): r.failures for r in results}
    assert failures == {
        ("people", None, "row_count"): 1,
        ("people", None, "expression"): 1,
        ("people", "id", "not_null"): 1,
        ("people", "id", "unique"): 1,
        ("people", "sex", "accepted_values"): 1,
        ("people", "age", "accepted_range"): 1,
        ("visits", "person_id", "relationships"): 1,
    }
    stored = con.execute("SELECT count(*) FROM audit.dq_results").fetchall()
    assert stored == [(7,)]


def test_errors_raise_but_warnings_and_tolerances_do_not(
    dq_project: tuple[Path, Path], con: duckdb.DuckDBPyConnection
) -> None:
    sql_dir, checks = dq_project
    _write_checks(
        checks,
        """
models:
  people:
    columns:
      id:
        - not_null: {severity: warn}
        - unique: {max_failures: 1}
""",
    )
    assert all(r.passed or r.severity == "warn" for r in run_checks(con, checks, sql_dir))

    _write_checks(checks, "models:\n  people:\n    columns:\n      id: [not_null]\n")
    with pytest.raises(DataQualityError):
        run_checks(con, checks, sql_dir)


def test_unknown_test_and_model_are_rejected(
    dq_project: tuple[Path, Path], con: duckdb.DuckDBPyConnection
) -> None:
    sql_dir, checks = dq_project
    with pytest.raises(ValueError, match="Unknown data quality test"):
        compile_check("t", "c", "made_up", {}, {})
    _write_checks(checks, "models:\n  ghosts:\n    columns:\n      id: [not_null]\n")
    with pytest.raises(ValueError, match="unknown model"):
        run_checks(con, checks, sql_dir)
