# Airflow image with the ChessPulse pipeline installed in its OWN virtualenv.
# Airflow and the pipeline (dbt, pyarrow, duckdb) have independent dependency trees; keeping
# them apart avoids constraint conflicts. Airflow only orchestrates: tasks call the
# `chesspulse` CLI from /opt/chesspulse/.venv.
FROM ghcr.io/astral-sh/uv:0.11.32 AS uv

FROM apache/airflow:3.4.0-python3.12

COPY --from=uv /uv /usr/local/bin/uv

USER root
RUN mkdir -p /opt/chesspulse/app && chown -R airflow:0 /opt/chesspulse
USER airflow

ENV UV_PROJECT_ENVIRONMENT=/opt/chesspulse/.venv \
    UV_PYTHON=3.12 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1

WORKDIR /opt/chesspulse/app

# Dependencies first (cached layer), then the project itself.
COPY --chown=airflow:0 pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-default-groups --group transform --no-install-project
COPY --chown=airflow:0 src ./src
RUN uv sync --frozen --no-default-groups --group transform \
 && /opt/chesspulse/.venv/bin/python -c "import duckdb; duckdb.sql('INSTALL httpfs; INSTALL parquet')"

# At runtime docker-compose mounts the repo over /opt/chesspulse/app. The project is installed
# in editable mode, so DAG and pipeline code changes apply without rebuilding the image.
WORKDIR /opt/airflow
