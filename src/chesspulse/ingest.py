"""Ingestion steps.

source  --(ingest_bronze)-->  bronze (raw .pgn.zst, byte-for-byte copy, checksum-verified)
bronze  --(bronze_to_silver)-->  silver (typed Parquet, one row per game)

Both steps are idempotent: re-running a month yields the same result, never duplicates.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import time
from datetime import UTC, datetime

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import zstandard

from chesspulse import lake
from chesspulse.config import Settings
from chesspulse.pgn import ParseStats, iter_games, to_record

log = logging.getLogger(__name__)

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
CHUNK = 8 * 1024 * 1024
BATCH_ROWS = 200_000  # rows per Parquet row group
FILE_ROWS = 5_000_000  # rows per Parquet file (keeps files ~ a few hundred MB on big months)

SILVER_GAMES_SCHEMA = pa.schema(
    [
        ("game_id", pa.string()),
        ("event", pa.string()),
        ("site", pa.string()),
        ("played_at", pa.timestamp("s", tz="UTC")),
        ("white", pa.string()),
        ("black", pa.string()),
        ("result", pa.string()),
        ("white_elo", pa.int32()),
        ("black_elo", pa.int32()),
        ("white_rating_diff", pa.int32()),
        ("black_rating_diff", pa.int32()),
        ("white_title", pa.string()),
        ("black_title", pa.string()),
        ("eco", pa.string()),
        ("opening", pa.string()),
        ("time_control", pa.string()),
        ("base_seconds", pa.int32()),
        ("increment_seconds", pa.int32()),
        ("termination", pa.string()),
        ("ply_count", pa.int32()),
        ("has_clock", pa.bool_()),
        ("has_eval", pa.bool_()),
        ("movetext", pa.string()),
        ("ingested_at", pa.timestamp("s", tz="UTC")),
    ]
)


def validate_month(month: str) -> str:
    if not MONTH_RE.match(month):
        raise ValueError(f"month must look like YYYY-MM, got {month!r}")
    return month


def _file_name(month: str) -> str:
    return f"lichess_db_standard_rated_{month}.pgn.zst"


def _expected_sha256(client: httpx.Client, settings: Settings, file_name: str) -> str | None:
    resp = client.get(f"{settings.lichess_db_base_url}/sha256sums.txt")
    if resp.status_code != 200:
        return None
    for line in resp.text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == file_name:
            return parts[0]
    return None


def ingest_bronze(settings: Settings, month: str, force: bool = False) -> dict:
    """Stream the monthly dump from Lichess straight into the lake (no local temp file)."""
    validate_month(month)
    fs = lake.filesystem(settings)
    lake.ensure_bucket(fs, settings)
    file_name = _file_name(month)
    prefix = lake.bronze_prefix(settings, month)
    object_path = f"{prefix}/{file_name}"
    manifest_path = f"{prefix}/_manifest.json"
    url = f"{settings.lichess_db_base_url}/{file_name}"

    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60.0, read=300.0)) as client:
        if not force and lake.exists(fs, manifest_path):
            manifest = lake.read_json(fs, manifest_path)
            if lake.size(fs, object_path) == manifest.get("bytes"):
                log.info("bronze %s already present (%s bytes), skipping", month, manifest["bytes"])
                return manifest

        expected = _expected_sha256(client, settings, file_name)
        sha = hashlib.sha256()
        written = 0
        started = time.monotonic()
        log.info("downloading %s -> s3://%s", url, object_path)
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0)) or None
            with fs.open_output_stream(object_path, compression=None) as out:
                next_log = 0
                for chunk in resp.iter_bytes(CHUNK):
                    out.write(chunk)
                    sha.update(chunk)
                    written += len(chunk)
                    if written >= next_log:
                        pct = f"{written / total:.0%}" if total else "?"
                        log.info("  %.1f MB (%s)", written / 1e6, pct)
                        next_log += 256 * 1024 * 1024

        digest = sha.hexdigest()
        if expected and digest != expected:
            fs.delete_file(object_path)
            raise RuntimeError(f"checksum mismatch for {file_name}: {digest} != {expected}")

        manifest = {
            "source_url": url,
            "file_name": file_name,
            "month": month,
            "bytes": written,
            "sha256": digest,
            "sha256_verified": expected is not None,
            "downloaded_at": datetime.now(UTC).isoformat(),
            "duration_seconds": round(time.monotonic() - started, 1),
        }
        lake.write_json(fs, manifest_path, manifest)
        log.info(
            "bronze %s done: %.1f MB, sha256 verified=%s", month, written / 1e6, bool(expected)
        )
        return manifest


def bronze_to_silver(settings: Settings, month: str) -> dict:
    """Parse the raw dump into typed Parquet. Overwrites the month's partition (idempotent)."""
    validate_month(month)
    fs = lake.filesystem(settings)
    bronze_path = f"{lake.bronze_prefix(settings, month)}/{_file_name(month)}"
    out_prefix = lake.silver_games_prefix(settings, month)
    if not lake.exists(fs, bronze_path):
        raise FileNotFoundError(f"bronze object missing: s3://{bronze_path} (run ingest-bronze)")

    lake.delete_prefix(fs, out_prefix)
    ingested_at = datetime.now(UTC).replace(microsecond=0)
    stats = ParseStats()
    started = time.monotonic()
    files_written = 0
    rows_in_file = 0
    writer: pq.ParquetWriter | None = None
    batch: list[dict] = []

    def flush() -> None:
        nonlocal writer, rows_in_file, files_written
        if not batch:
            return
        if writer is None:
            path = f"{out_prefix}/part-{files_written:05d}.parquet"
            writer = pq.ParquetWriter(
                path, SILVER_GAMES_SCHEMA, filesystem=fs, compression="zstd"
            )
            files_written += 1
        writer.write_table(pa.Table.from_pylist(batch, schema=SILVER_GAMES_SCHEMA))
        rows_in_file += len(batch)
        batch.clear()
        if rows_in_file >= FILE_ROWS:
            writer.close()
            writer, rows_in_file = None, 0

    try:
        with fs.open_input_stream(bronze_path, compression=None) as raw:
            # Lichess dumps can use long-distance matching windows; allow up to 2 GiB.
            dctx = zstandard.ZstdDecompressor(max_window_size=2**31)
            text = io.TextIOWrapper(dctx.stream_reader(raw), encoding="utf-8", errors="replace")
            for game in iter_games(text, stats):
                record = to_record(game, stats)
                record["ingested_at"] = ingested_at
                batch.append(record)
                if len(batch) >= BATCH_ROWS:
                    flush()
                    if stats.games % 1_000_000 < BATCH_ROWS:
                        rate = stats.games / (time.monotonic() - started)
                        log.info("  %s games parsed (%.0f games/s)", f"{stats.games:,}", rate)
            flush()
    finally:
        if writer is not None:
            writer.close()

    elapsed = time.monotonic() - started
    summary = {
        "month": month,
        "games": stats.games,
        "files": files_written,
        "malformed_lines": stats.malformed_lines,
        "unknown_headers": stats.unknown_headers,
        "seconds": round(elapsed, 1),
        "games_per_second": round(stats.games / elapsed) if elapsed else None,
    }
    log.info("silver %s done: %s", month, summary)
    return summary
