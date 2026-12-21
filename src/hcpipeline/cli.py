"""Command-line interface: ``hcpipeline <command>``."""

from __future__ import annotations

import argparse
import logging
import sys

import duckdb

from hcpipeline import __version__
from hcpipeline.config import ConfigError, Settings, load_settings
from hcpipeline.logging_utils import configure_logging
from hcpipeline.orchestrate import build_pipeline

logger = logging.getLogger("hcpipeline")

STEPS = ["generate", "ingest", "transform", "quality", "train"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hcpipeline",
        description="Healthcare analytics pipeline on synthetic EHR data.",
    )
    parser.add_argument(
        "--config", help="Path to pipeline YAML (default: $HCP_CONFIG or config/pipeline.yaml)"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run the full pipeline DAG")
    run.add_argument("--only", nargs="+", choices=STEPS, help="Run only these steps")
    for step, text in [
        ("generate", "Generate synthetic raw extracts"),
        ("ingest", "Validate raw extracts and load them to DuckDB"),
        ("transform", "Build staging, intermediate and mart models"),
        ("quality", "Run data quality checks"),
        ("train", "Train and evaluate the readmission model"),
    ]:
        sub.add_parser(step, help=text)
    sub.add_parser("show-config", help="Print the resolved configuration")
    query = sub.add_parser("query", help="Run a read-only SQL query against the warehouse")
    query.add_argument("sql")
    return parser


def _query(settings: Settings, sql: str) -> None:
    with duckdb.connect(str(settings.paths.warehouse_path), read_only=True) as con:
        print(con.sql(sql))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings(args.config)
    except ConfigError as exc:
        configure_logging()
        logger.error("%s", exc)
        return 2
    configure_logging(settings.log_level)

    if args.command == "show-config":
        print(settings.model_dump_json(indent=2))
        return 0
    if args.command == "query":
        try:
            _query(settings, args.sql)
        except duckdb.Error as exc:
            logger.error("Query failed: %s", exc)
            return 1
        return 0

    only = args.only if args.command == "run" else [args.command]
    run = build_pipeline().run(settings, only=only)
    for task in run.tasks:
        logger.info(
            "%-10s %-8s attempts=%d %.1fs", task.name, task.status, task.attempts, task.duration_s
        )
    return 0 if run.succeeded else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
