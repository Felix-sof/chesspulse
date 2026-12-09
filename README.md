# ChessPulse Data Platform

[![CI](https://github.com/Felix-sof/chesspulse/actions/workflows/ci.yml/badge.svg)](https://github.com/Felix-sof/chesspulse/actions/workflows/ci.yml)

An end-to-end data engineering project on the [Lichess open database](https://database.lichess.org/):
it collects, stores, transforms, models, tests and visualizes millions of rated chess games,
using a local, fully open-source stack.

> Personal learning and portfolio project. Not affiliated with Lichess. Game data is
> released by Lichess under [CC0](https://creativecommons.org/publicdomain/zero/1.0/).

![Dashboard](docs/images/dashboard.png)

## Architecture

```mermaid
flowchart LR
    A[Lichess monthly dumps<br/>.pgn.zst + sha256] -->|ingest-bronze<br/>stream, verify checksum| B[(Bronze<br/>raw .pgn.zst)]
    B -->|bronze-to-silver<br/>stream-parse PGN| C[(Silver<br/>typed Parquet)]
    C -->|dbt + DuckDB| D[(Gold<br/>star schema)]
    D --> E[(Analytics marts)]
    E --> F[Streamlit + Altair<br/>interactive dashboard]
    P[Lichess / chess.com<br/>player APIs] -->|one player's games,<br/>on demand| F
    O{{Airflow}} -.->|chesspulse_ingest_monthly| B
    O -.->|silver_games asset event<br/>triggers chesspulse_transform| D
    subgraph Lake [S3-compatible object storage - RustFS]
        B
        C
    end
    subgraph Warehouse [DuckDB file]
        D
        E
    end
```

| Layer | Where | Format | Grain / content |
|---|---|---|---|
| Bronze | `s3://chesspulse-lake/bronze/lichess/standard/month=YYYY-MM/` | original `.pgn.zst` + `_manifest.json` | byte-for-byte copy of the source, checksum-verified |
| Silver | `s3://chesspulse-lake/silver/games/source_month=YYYY-MM/` | Parquet (zstd) | one row per game, typed columns |
| Staging | DuckDB `staging` schema | view | cleaned, renamed, de-duplicated |
| Core | DuckDB `core` schema | tables | star schema: `fct_games` + `dim_players`, `dim_openings`, `dim_time_controls`, `dim_dates` |
| Analytics | DuckDB `analytics` schema | tables | marts that answer specific questions; the dashboard reads only these |

## Stack

| Concern | Tool |
|---|---|
| Language / packaging | Python 3.11, [uv](https://docs.astral.sh/uv/) |
| Object storage (data lake) | [RustFS](https://github.com/rustfs/rustfs) (S3 API) in Docker |
| File format | Apache Parquet via PyArrow |
| Transformations & tests | [dbt](https://www.getdbt.com/) with the DuckDB adapter |
| Query engine / warehouse | [DuckDB](https://duckdb.org/) |
| Orchestration | [Apache Airflow 3](https://airflow.apache.org/) (LocalExecutor, Postgres) in Docker |
| Dashboard | Streamlit + [Altair](https://altair-viz.github.io/) (Vega-Lite), dark theme, colorblind mode |
| Quality | pytest, ruff, dbt data tests |

## Quickstart

Requirements: Docker, [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
cp .env.example .env                 # local dev credentials
docker compose up -d                 # start the data lake (console: http://127.0.0.1:9001/rustfs/console/)
uv sync                              # install dependencies

uv run chesspulse run 2013-01:2013-02    # download -> bronze -> silver -> dbt build
uv run chesspulse dashboard              # http://127.0.0.1:8501
```

With Airflow (orchestrated monthly loads and backfills):

```bash
docker compose --profile airflow up -d   # Airflow UI: http://127.0.0.1:8080
docker compose exec airflow-scheduler airflow dags unpause chesspulse_ingest_monthly
docker compose exec airflow-scheduler airflow dags unpause chesspulse_transform
# load March to May 2013: one run per month, on the 2nd of the following month
docker compose exec airflow-scheduler airflow backfill create     --dag-id chesspulse_ingest_monthly --from-date 2013-04-01 --to-date 2013-06-03
```

Individual steps:

```bash
uv run chesspulse ingest-bronze 2013-01          # download into the lake (skips if already there)
uv run chesspulse bronze-to-silver 2013-01       # parse into Parquet (overwrites the month)
uv run chesspulse transform                      # dbt build: models + tests
uv run chesspulse transform -s fct_games+        # any dbt selector
uv run pytest && uv run ruff check .             # code tests and lint
```

## Data model

`fct_games` holds one row per rated game: player, opening, date and time control keys,
both ratings, rating difference, the Elo-formula expected score, the result and game length.

- `dim_players`: one row per player (usernames are case-insensitive, so the key is lower-case).
  SCD type 1: it keeps the latest attributes. Historical ratings live on the fact rows.
- `dim_openings`: ECO code + Lichess opening name, split into family and variation.
- `dim_time_controls`: base/increment and Lichess' speed rule (`base + 40 * increment`).
- `dim_dates`: calendar with an `is_complete_day` flag (see below).

## Data quality

`dbt build` runs about 52 checks on every load, including:

- primary keys unique and not null; every foreign key in `fct_games` resolves to its dimension;
- accepted values (results, speeds) and ranges (ratings 400 to 3500, expected score 0 to 1);
- **reconciliation**: every distinct game in silver reaches the fact table, and every
  additive mart sums back to the fact table's game count;
- **business rule** (warn): a winner never loses rating. It flags a couple of real games
  where the source itself has this anomaly (e.g. a player below the rating floor);
- **budget** (warn): the dashboard's cross-filter cube must stay small enough for a browser.

The ingestion verifies each download against Lichess' published SHA-256 and reports
malformed lines and unknown PGN headers, which shows when the source schema drifts.

## Design decisions and what I learned

- **Stream everything.** Recent monthly dumps are tens of GB compressed. Downloads stream
  straight into object storage and parsing streams from it. The pipeline never needs the
  whole file on disk or in memory.
- **Idempotent loads.** Bronze is skipped when the manifest and object size match; silver
  overwrites its month's partition; staging de-duplicates on `game_id`. Re-running any
  month never creates duplicates.
- **Measure before optimizing.** The first parser ran at about 5k games/s end to end.
  Profiling showed the time went into per-token regexes and `strptime`, not I/O. Switching
  those to C-level string operations doubled throughput, with zero differences in output
  over 121k games.
- **Lichess cuts monthly files on French time, not UTC.** The January 2013 file runs from
  2012-12-31 23:00 to 2013-01-31 22:59 UTC. So the last hour of each UTC day is in the next
  month's file. `dim_dates.is_complete_day` is true only when both files are loaded, and
  the dashboard leaves partial days out instead of showing a false drop in activity.
- **Marts store additive measures.** They hold counts and sums, never pre-computed rates,
  so the dashboard can filter any slice and then compute correct rates.
- **Pin the warehouse timezone to UTC.** Otherwise DuckDB renders timestamps in the
  laptop's local time and daily or hourly analyses shift.
- **Two DAGs joined by a data asset.** `chesspulse_ingest_monthly` loads one month (it first
  waits, with a rescheduling sensor, until the dump is listed in Lichess' checksum file) and
  emits a `silver_games` asset event. `chesspulse_transform` runs `dbt build` on that event.
  Months can load in parallel during a backfill, while dbt, the single DuckDB writer, never
  runs twice at once. Airflow only calls the `chesspulse` CLI from its own virtualenv, so
  every step also runs by hand, and Airflow's dependencies never clash with dbt's.
- **A kill switch for the schedule.** Unpausing a cron DAG can start a run for the latest
  month immediately, and a recent month is about 30 GB. Until the pipeline is sized for
  that, scheduled runs skip themselves (`CHESSPULSE_SCHEDULED_INGEST`); backfills and manual
  runs still work. I found this by checking `next-execution` before unpausing.
- **Cross-filtering needs a cube, not raw rows.** The explorer's linked views (click,
  shift+click, brush, legend) filter in the browser with Vega-Lite selections. That is
  instant only on small data, so dbt builds `mart_game_cube`: about 15k pre-aggregated rows
  covering speed x rating band x opening x ending x result. Server-side filters (the top row)
  re-query DuckDB; in-chart selections never leave the browser.
- **Colorblind mode is more than a palette swap.** The default palette already passes CVD
  checks; the toggle (kept in the URL as `?cb=1`) switches to Okabe-Ito-based hues and adds
  secondary encodings: dash patterns per speed, marker shapes, and share labels on stacked
  bars, so nothing relies on color alone. Each hue was refitted into the dark theme's
  lightness band and validated on every pair. Okabe-Ito's yellow did not survive: dimmed to
  fit a dark background it becomes mustard, which deuteranopes cannot tell from orange
  (dE 0.8), so "classical" uses Paul Tol's wine instead.
- **Player report: live API, population benchmark.** A username lookup pulls one player's
  latest rated games from the Lichess API (one streamed NDJSON request, about 20 games per
  second) or the chess.com API (one request per month, strictly serial or it answers 429).
  Both are normalized to one shape in `src/chesspulse/player.py`. The page then measures the
  player against their own rating changes (the next 100-point mark costs N net wins at their
  median gain per win), against the Elo formula, and against Lichess players at the same
  rating from the warehouse marts. Habits (after a loss, late in a session, time of day) are
  scored versus the Elo expectation, so a run of strong opponents doesn't look like tilt.
  chess.com gives no rating change per game, so it is derived from consecutive games, and its
  opening names are mapped onto Lichess families by longest prefix, then by ECO code. A
  whole-site chess.com dataset is not feasible this way: there is no bulk dump, only
  player-by-player crawling.
- **Test charts in a real browser.** Two interaction bugs passed every unit test and only
  showed up when Playwright clicked through the page and the console was read: a selection
  defined on one layer ignores clicks on another layer (fixed with an invisible full-size
  hit layer on top), and an interval brush crashes Streamlit's CSP-safe Vega interpreter when
  another view changes its data and scale (fixed with a fixed x domain).
- **Environment gotchas.** MinIO stopped publishing community Docker images in 2025, so
  the lake runs on RustFS (same S3 API). On Windows, `localhost` resolves to IPv6 first and
  the AWS SDK inside PyArrow fails, so the endpoint is `127.0.0.1`.

## First findings (Jan to May 2013, 741k games)

- **The Elo formula overrates favorites.** At every rating gap, the higher-rated player
  scores 3 to 5 points below the formula's expectation. With a 200-point gap: 78.3%
  expected, 73.1% actual.
- **White scores about 53%**, in line with the usual first-move advantage.
- **Bullet is decided by the clock.** Half of bullet games end on time, against 17% in
  classical.
- **The most played defense works.** The Sicilian is the most common opening family (10% of
  games) and one of the few where black outscores white: white gets only 46.9%.

## Roadmap

- [x] Ingestion: bronze and silver layers, checksums, idempotency
- [x] dbt star schema, analytics marts, data tests
- [x] Dashboard
- [x] Orchestration with Airflow: scheduled monthly loads, backfills, asset-triggered dbt
- [x] Interactive dashboard: cross-filtering explorer, drill-down opening table
- [x] Player report: Lichess or chess.com username, next rating mark, habits, opening benchmark
- [ ] Scale: a full recent month (about 90M games) with parallel parsing and PySpark; compare with DuckDB
- [ ] Move-level data: clocks (`%clk`) and engine evaluations (`%eval`), blunders under time pressure
- [ ] Streaming: Lichess live game feed through Redpanda (Kafka API)
- [x] CI: GitHub Actions runs lint, unit tests, DAG integrity tests and the whole pipeline
  (bronze, silver, `dbt build`, idempotent re-run, dashboard smoke test) on a sample month

## Project layout

```
src/chesspulse/     pipeline code: config, lake access, PGN parser, ingestion, CLI
dbt/                dbt project: staging -> core (star schema) -> analytics marts, tests
orchestration/      Airflow image (Dockerfile) and DAGs
dashboard/          Streamlit app: population page, player report, chart theme
tests/              pytest: parser, player report logic, DAG integrity, dashboard smoke tests
.github/workflows/  CI: lint + tests, DAG checks, end-to-end pipeline on a sample month
docker-compose.yml  local data lake, plus Airflow under the "airflow" profile
```
