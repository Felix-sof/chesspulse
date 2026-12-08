# ChessPulse Data Platform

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
    E --> F[Streamlit dashboard]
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
| Dashboard | Streamlit + Plotly |
| Quality | pytest, ruff, dbt data tests |

## Quickstart

Requirements: Docker, [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
cp .env.example .env                 # local dev credentials
docker compose up -d                 # start the data lake (console: http://127.0.0.1:9001)
uv sync                              # install dependencies

uv run chesspulse run 2013-01:2013-02    # download -> bronze -> silver -> dbt build
uv run chesspulse dashboard              # http://127.0.0.1:8501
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

`dbt build` runs about 48 checks on every load, including:

- primary keys unique and not null; every foreign key in `fct_games` resolves to its dimension;
- accepted values (results, speeds) and ranges (ratings 400 to 3500, expected score 0 to 1);
- **reconciliation**: every distinct game in silver reaches the fact table, and every
  additive mart sums back to the fact table's game count;
- **business rule** (warn): a winner never loses rating. It flags one real game in
  January 2013 where the source itself has this anomaly (a player below the rating floor).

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
- **Environment gotchas.** MinIO stopped publishing community Docker images in 2025, so
  the lake runs on RustFS (same S3 API). On Windows, `localhost` resolves to IPv6 first and
  the AWS SDK inside PyArrow fails, so the endpoint is `127.0.0.1`.

## First findings (Jan to Feb 2013, 245k games)

- **The Elo formula overrates favorites.** At every rating gap, the higher-rated player
  scores 2 to 5 points below the formula's expectation. With a 200-point gap: 78% expected,
  about 73% actual.
- **White scores about 53%**, in line with the usual first-move advantage.
- **Bullet is decided by the clock.** About half of bullet games end on time, against about
  16% in classical.

## Roadmap

- [x] Ingestion: bronze and silver layers, checksums, idempotency
- [x] dbt star schema, analytics marts, data tests
- [x] Dashboard
- [ ] Orchestration with Airflow: scheduled monthly loads and backfills
- [ ] Scale: a full recent month (about 90M games) with parallel parsing and PySpark; compare with DuckDB
- [ ] Move-level data: clocks (`%clk`) and engine evaluations (`%eval`), blunders under time pressure
- [ ] Streaming: Lichess live game feed through Redpanda (Kafka API)
- [ ] CI/CD: GitHub Actions running lint, tests and `dbt build` on a sample month

## Project layout

```
src/chesspulse/     pipeline code: config, lake access, PGN parser, ingestion, CLI
dbt/                dbt project: staging -> core (star schema) -> analytics marts, tests
dashboard/          Streamlit app and chart theme
tests/              pytest: parser unit tests, dashboard smoke test
docker-compose.yml  local data lake
```
