"""Runtime settings, read from environment variables (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_use_ssl: bool
    lake_bucket: str
    lichess_db_base_url: str

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            s3_endpoint=os.getenv("S3_ENDPOINT", "127.0.0.1:9000"),
            s3_access_key=os.getenv("S3_ACCESS_KEY", "chesspulse"),
            s3_secret_key=os.getenv("S3_SECRET_KEY", "chesspulse-dev-secret"),
            s3_use_ssl=os.getenv("S3_USE_SSL", "false").lower() == "true",
            lake_bucket=os.getenv("LAKE_BUCKET", "chesspulse-lake"),
            lichess_db_base_url=os.getenv(
                "LICHESS_DB_BASE_URL", "https://database.lichess.org/standard"
            ),
        )
