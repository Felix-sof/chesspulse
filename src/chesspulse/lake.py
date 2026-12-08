"""Data lake access (S3-compatible object storage, MinIO locally).

Layout (medallion architecture):

    <bucket>/bronze/lichess/standard/month=YYYY-MM/<original file>.pgn.zst   raw, immutable
    <bucket>/bronze/lichess/standard/month=YYYY-MM/_manifest.json            lineage metadata
    <bucket>/silver/games/source_month=YYYY-MM/part-NNNNN.parquet            typed, one row per game
"""

from __future__ import annotations

import json
from typing import Any

from pyarrow import fs as pafs

from chesspulse.config import Settings


def filesystem(settings: Settings) -> pafs.S3FileSystem:
    return pafs.S3FileSystem(
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        endpoint_override=settings.s3_endpoint,
        scheme="https" if settings.s3_use_ssl else "http",
        region="us-east-1",
        allow_bucket_creation=True,
    )


def ensure_bucket(lake: pafs.FileSystem, settings: Settings) -> None:
    if not exists(lake, settings.lake_bucket):
        lake.create_dir(settings.lake_bucket)


def bronze_prefix(settings: Settings, month: str) -> str:
    return f"{settings.lake_bucket}/bronze/lichess/standard/month={month}"


def silver_games_prefix(settings: Settings, month: str) -> str:
    return f"{settings.lake_bucket}/silver/games/source_month={month}"


def exists(lake: pafs.FileSystem, path: str) -> bool:
    return lake.get_file_info(path).type != pafs.FileType.NotFound


def size(lake: pafs.FileSystem, path: str) -> int | None:
    info = lake.get_file_info(path)
    return None if info.type == pafs.FileType.NotFound else info.size


def write_json(lake: pafs.FileSystem, path: str, payload: dict[str, Any]) -> None:
    with lake.open_output_stream(path, compression=None) as out:
        out.write(json.dumps(payload, indent=2, default=str).encode("utf-8"))


def read_json(lake: pafs.FileSystem, path: str) -> dict[str, Any]:
    with lake.open_input_stream(path, compression=None) as src:
        return json.loads(src.read().decode("utf-8"))


def delete_prefix(lake: pafs.FileSystem, path: str) -> None:
    if exists(lake, path):
        lake.delete_dir_contents(path, missing_dir_ok=True)
