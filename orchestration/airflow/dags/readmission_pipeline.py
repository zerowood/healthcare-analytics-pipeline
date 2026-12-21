"""Example Airflow DAG that schedules the same pipeline steps nightly.

Airflow is not a runtime dependency of this project; this file shows how the
``hcpipeline`` CLI maps onto a production scheduler. Each step runs in the project's
Docker image, so the scheduler only needs Docker access and environment variables.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.providers.docker.operators.docker import DockerOperator

IMAGE = "healthcare-analytics-pipeline:latest"
ENV = {
    "HCP_ENV": "prod",
    "HCP_LOG_FORMAT": "json",
    "HCP_WAREHOUSE_PATH": "/data/warehouse.duckdb",
    "HCP_RAW_DIR": "/data/raw",
    "HCP_ARTIFACTS_DIR": "/data/artifacts",
}

default_args = {
    "owner": "data-engineering",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
    "email_on_failure": True,
}

with DAG(
    dag_id="readmission_pipeline",
    description="Ingest EHR extracts, build the warehouse, test it, retrain the model",
    start_date=datetime(2026, 1, 1),
    schedule="0 3 * * *",
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["healthcare", "readmissions"],
) as dag:
    steps = {
        name: DockerOperator(
            task_id=name,
            image=IMAGE,
            command=name,
            environment=ENV,
            mounts=[],  # mount a persistent volume at /data in a real deployment
            auto_remove="success",
        )
        for name in ("generate", "ingest", "transform", "quality", "train")
    }
    (
        steps["generate"]
        >> steps["ingest"]
        >> steps["transform"]
        >> steps["quality"]
        >> steps["train"]
    )
