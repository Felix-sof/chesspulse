"""DAG integrity tests. They need Airflow, which is not a project dependency (it runs in its own
image), so they are skipped locally and run in CI's dedicated `dags` job."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("airflow")

from airflow.dag_processing.dagbag import DagBag  # noqa: E402
from airflow.sdk.exceptions import AirflowSkipException  # noqa: E402

DAGS_DIR = Path(__file__).resolve().parents[1] / "orchestration" / "dags"


@pytest.fixture(scope="module")
def dagbag() -> DagBag:
    return DagBag(str(DAGS_DIR))


def test_no_import_errors(dagbag):
    assert dagbag.import_errors == {}
    assert set(dagbag.dags) == {"chesspulse_ingest_monthly", "chesspulse_transform"}


def test_ingest_task_order(dagbag):
    dag = dagbag.dags["chesspulse_ingest_monthly"]
    down = {t.task_id: t.downstream_task_ids for t in dag.tasks}
    assert "wait_for_lichess_dump" in down["resolve_month"]
    assert "ingest_bronze" in down["wait_for_lichess_dump"]
    assert "bronze_to_silver" in down["ingest_bronze"]


def test_transform_is_asset_triggered_and_single_writer(dagbag):
    dag = dagbag.dags["chesspulse_transform"]
    assert type(dag.timetable).__name__ == "AssetTriggeredTimetable"
    assert dag.max_active_runs == 1  # DuckDB allows a single writer


def _resolve(dagbag, run_type: str, logical_date=None, month=None):
    task = dagbag.dags["chesspulse_ingest_monthly"].get_task("resolve_month")
    run_after = logical_date or datetime(2026, 12, 9, tzinfo=UTC)
    return task.python_callable(
        params={"month": month},
        logical_date=logical_date,
        dag_run=SimpleNamespace(run_type=run_type, run_after=run_after),
    )


def test_backfill_loads_the_previous_month(dagbag):
    assert _resolve(dagbag, "backfill", datetime(2013, 4, 2, 6, tzinfo=UTC)) == "2013-03"
    assert _resolve(dagbag, "backfill", datetime(2014, 1, 2, 6, tzinfo=UTC)) == "2013-12"


def test_manual_month_param_wins(dagbag):
    assert _resolve(dagbag, "manual", month="2013-07") == "2013-07"


def test_scheduled_runs_are_off_by_default(dagbag, monkeypatch):
    monkeypatch.delenv("CHESSPULSE_SCHEDULED_INGEST", raising=False)
    with pytest.raises(AirflowSkipException):
        _resolve(dagbag, "scheduled", datetime(2026, 12, 2, 6, tzinfo=UTC))
    monkeypatch.setenv("CHESSPULSE_SCHEDULED_INGEST", "on")
    assert _resolve(dagbag, "scheduled", datetime(2026, 12, 2, 6, tzinfo=UTC)) == "2026-11"
