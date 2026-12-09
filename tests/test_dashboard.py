"""Smoke test: the dashboard renders against the built warehouse without raising."""

import os
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
WAREHOUSE = Path(__file__).resolve().parents[1] / "warehouse" / "chesspulse.duckdb"


# Locally the test is skipped until the pipeline has run. CI sets CHESSPULSE_REQUIRE_WAREHOUSE
# so that a missing warehouse fails loudly instead of passing as "skipped".
@pytest.mark.skipif(
    not WAREHOUSE.exists() and not os.getenv("CHESSPULSE_REQUIRE_WAREHOUSE"),
    reason="warehouse not built (run the pipeline first)",
)
def test_dashboard_renders_without_errors():
    assert WAREHOUSE.exists(), f"warehouse missing at {WAREHOUSE}"
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == "ChessPulse"
    assert len(at.metric) == 5
