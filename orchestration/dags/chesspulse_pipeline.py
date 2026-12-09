"""ChessPulse orchestration: two DAGs connected by a data asset.

chesspulse_ingest_monthly   wait for Lichess dump -> bronze -> silver   (emits SILVER_GAMES)
chesspulse_transform        dbt build: models + tests                   (runs on SILVER_GAMES)

Why two DAGs: ingestion is per month and can run in parallel during a backfill, while the
DuckDB warehouse allows a single writer. Splitting on the silver asset lets months load
concurrently while dbt runs one at a time, and lets the transform run on its own (manual
trigger) after model changes, without re-ingesting anything.

The pipeline itself lives in the `chesspulse` package. Airflow only calls its CLI, so every
step can also be run by hand outside Airflow with exactly the same behavior.
"""

from __future__ import annotations

import os
import urllib.request
from datetime import UTC, datetime, timedelta

from airflow.sdk import Asset, Param, PokeReturnValue, dag, task
from airflow.sdk.exceptions import AirflowSkipException
from airflow.timetables.trigger import CronTriggerTimetable

CLI = "/opt/chesspulse/.venv/bin/chesspulse"
APP_DIR = "/opt/chesspulse/app"
BUCKET = os.environ.get("LAKE_BUCKET", "chesspulse-lake")
LICHESS_BASE = os.environ.get("LICHESS_DB_BASE_URL", "https://database.lichess.org/standard")

SILVER_GAMES = Asset(name="silver_games", uri=f"s3://{BUCKET}/silver/games")


@dag(
    dag_id="chesspulse_ingest_monthly",
    description="Load one Lichess monthly dump into the lake (bronze + silver).",
    # Lichess publishes month M early in month M+1. Run on the 2nd and let the sensor wait
    # if the dump is late. run_immediately=False: unpausing the DAG must not start a run for the
    # latest (huge) month on the spot; the first scheduled run is the next cron time.
    schedule=CronTriggerTimetable("0 6 2 * *", timezone="UTC", run_immediately=False),
    start_date=datetime(2013, 2, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=3,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=10)},
    params={
        "month": Param(
            None,
            type=["null", "string"],
            pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
            description="YYYY-MM to load. Empty = the month before the run date.",
        )
    },
    tags=["chesspulse", "ingest"],
    doc_md=__doc__,
)
def chesspulse_ingest_monthly():
    @task
    def resolve_month(**context) -> str:
        """The month to load: the `month` param, else the month before the run date."""
        # Kill switch: a recent month is ~30 GB / ~90M games. Until the pipeline is sized for
        # that, cron-scheduled runs are skipped; backfills and manual runs still work.
        is_scheduled = str(context["dag_run"].run_type).lower().endswith("scheduled")
        if is_scheduled and os.environ.get("CHESSPULSE_SCHEDULED_INGEST", "off") != "on":
            raise AirflowSkipException("Scheduled ingestion is off (CHESSPULSE_SCHEDULED_INGEST)")
        if context["params"].get("month"):
            return context["params"]["month"]
        run_date = context["logical_date"] or context["dag_run"].run_after
        return (run_date.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")

    @task.sensor(poke_interval=3600, timeout=10 * 24 * 3600, mode="reschedule")
    def wait_for_lichess_dump(month: str) -> PokeReturnValue:
        """Done when the dump is listed in Lichess' checksum file (i.e. fully published)."""
        filename = f"lichess_db_standard_rated_{month}.pgn.zst"
        with urllib.request.urlopen(f"{LICHESS_BASE}/sha256sums.txt", timeout=60) as resp:
            published = filename in resp.read().decode()
        return PokeReturnValue(is_done=published, xcom_value=month)

    @task.bash(cwd=APP_DIR, execution_timeout=timedelta(hours=12))
    def ingest_bronze(month: str) -> str:
        return f"{CLI} ingest-bronze {month}"

    @task.bash(cwd=APP_DIR, execution_timeout=timedelta(hours=12), outlets=[SILVER_GAMES])
    def bronze_to_silver(month: str) -> str:
        return f"{CLI} bronze-to-silver {month}"

    month = wait_for_lichess_dump(resolve_month())
    ingest_bronze(month) >> bronze_to_silver(month)


@dag(
    dag_id="chesspulse_transform",
    description="dbt build of the warehouse (staging, core, analytics) with all data tests.",
    schedule=[SILVER_GAMES],
    start_date=datetime(2013, 2, 1, tzinfo=UTC),
    catchup=False,
    # DuckDB has a single writer: never run two builds at once.
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=5)},
    tags=["chesspulse", "transform"],
    doc_md=__doc__,
)
def chesspulse_transform():
    @task.bash(cwd=APP_DIR, execution_timeout=timedelta(hours=2))
    def dbt_build() -> str:
        # A failing dbt test (severity error) fails this task: bad data never reaches the marts
        # silently.
        return f"{CLI} transform"

    dbt_build()


chesspulse_ingest_monthly()
chesspulse_transform()
