"""Command line entry point: `uv run chesspulse --help`."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import typer

from chesspulse import ingest
from chesspulse.config import Settings

app = typer.Typer(help="ChessPulse data platform pipeline.", no_args_is_help=True)
REPO_ROOT = Path(__file__).resolve().parents[2]


def _months(spec: str) -> list[str]:
    """'2013-01' or '2013-01:2013-06' (inclusive range)."""
    start, _, end = spec.partition(":")
    end = end or start
    ingest.validate_month(start)
    ingest.validate_month(end)
    y, m = map(int, start.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= end:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


@app.callback()
def _setup(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )


@app.command("ingest-bronze")
def ingest_bronze_cmd(
    months: str = typer.Argument(..., help="YYYY-MM or YYYY-MM:YYYY-MM"),
    force: bool = typer.Option(False, help="Re-download even if already in the lake"),
) -> None:
    """Download Lichess monthly dumps into the bronze layer."""
    settings = Settings.from_env()
    for month in _months(months):
        ingest.ingest_bronze(settings, month, force=force)


@app.command("bronze-to-silver")
def bronze_to_silver_cmd(months: str = typer.Argument(..., help="YYYY-MM or YYYY-MM:YYYY-MM")):
    """Parse bronze dumps into typed Parquet in the silver layer."""
    settings = Settings.from_env()
    for month in _months(months):
        ingest.bronze_to_silver(settings, month)


@app.command("transform")
def transform_cmd(
    select: str = typer.Option(None, "--select", "-s", help="dbt selector"),
) -> None:
    """Build the warehouse (gold layer) with dbt: models + tests."""
    (REPO_ROOT / "warehouse").mkdir(exist_ok=True)
    # Use the dbt installed next to this interpreter, so it works without an activated venv
    # (e.g. when Airflow calls /opt/chesspulse/.venv/bin/chesspulse directly).
    dbt = shutil.which("dbt", path=str(Path(sys.executable).parent)) or "dbt"
    cmd = [dbt, "build", "--project-dir", "dbt", "--profiles-dir", "dbt"]
    if select:
        cmd += ["--select", select]
    raise typer.Exit(subprocess.call(cmd, cwd=REPO_ROOT, env=os.environ.copy()))


@app.command("dashboard")
def dashboard_cmd(port: int = typer.Option(8501, help="Port to serve on")) -> None:
    """Open the Streamlit dashboard on the warehouse marts."""
    cmd = [sys.executable, "-m", "streamlit", "run", "dashboard/app.py", "--server.port", str(port)]
    raise typer.Exit(subprocess.call(cmd, cwd=REPO_ROOT))


@app.command("run")
def run_cmd(months: str = typer.Argument(..., help="YYYY-MM or YYYY-MM:YYYY-MM")) -> None:
    """End to end: bronze -> silver for each month, then dbt build."""
    settings = Settings.from_env()
    for month in _months(months):
        ingest.ingest_bronze(settings, month)
        ingest.bronze_to_silver(settings, month)
    transform_cmd(select=None)


if __name__ == "__main__":
    sys.exit(app())
