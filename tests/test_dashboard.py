"""Smoke tests: both dashboard pages render against the built warehouse without raising."""

import os
import random
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
WAREHOUSE = Path(__file__).resolve().parents[1] / "warehouse" / "chesspulse.duckdb"

# Locally the tests are skipped until the pipeline has run. CI sets CHESSPULSE_REQUIRE_WAREHOUSE
# so that a missing warehouse fails loudly instead of passing as "skipped".
needs_warehouse = pytest.mark.skipif(
    not WAREHOUSE.exists() and not os.getenv("CHESSPULSE_REQUIRE_WAREHOUSE"),
    reason="warehouse not built (run the pipeline first)",
)


def app(**query_params):
    from streamlit.testing.v1 import AppTest

    assert WAREHOUSE.exists(), f"warehouse missing at {WAREHOUSE}"
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params.update(query_params)
    return at


@needs_warehouse
@pytest.mark.parametrize("colorblind", ["0", "1"], ids=["default", "colorblind"])
def test_population_page_renders(colorblind):
    at = app(cb=colorblind)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == "ChessPulse"
    assert len(at.metric) == 5
    assert at.toggle[0].value is (colorblind == "1")


@needs_warehouse
def test_player_page_asks_for_a_username():
    at = app()
    at.switch_page("player.py")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == "Player report"
    assert "username" in at.info[0].value


def fake_lichess_history(n=400, seed=7):
    """A plausible blitz history: sessions of games 10 minutes apart, rating drifting upward."""
    rng = random.Random(seed)
    games, rating, t = [], 1480, 1_700_000_000_000
    openings = ["Sicilian Defense: Open", "French Defense: Advance", "Italian Game",
                "Queen's Gambit Declined", "Caro-Kann Defense"]  # fmt: skip
    for i in range(n):
        t += 600_000 if i % 6 else 5 * 3_600_000
        opp = rating + rng.randint(-250, 250)
        white = rng.random() < 0.5
        roll = rng.random()
        result = "win" if roll < 0.52 else "draw" if roll < 0.57 else "loss"
        diff = {"win": 6, "draw": 0, "loss": -6}[result]
        winner = None if result == "draw" else ("white" if (result == "win") == white else "black")
        me = {"user": {"name": "Tester", "id": "tester"}, "rating": rating, "ratingDiff": diff}
        them = {"user": {"name": f"opp{i}", "id": f"opp{i}"}, "rating": opp}
        g = {"id": f"g{i}", "rated": True, "speed": "blitz", "createdAt": t, "lastMoveAt": t,
             "status": "outoftime" if rng.random() < 0.2 else "resign",
             "players": {"white": me if white else them, "black": them if white else me},
             "opening": {"eco": "B00", "name": rng.choice(openings)}}  # fmt: skip
        if winner:
            g["winner"] = winner
        games.append(g)
        rating += diff
    return games


@needs_warehouse
@pytest.mark.parametrize("colorblind", ["0", "1"], ids=["default", "colorblind"])
def test_player_report_renders_offline(monkeypatch, colorblind):
    import chesspulse.player as player

    history = fake_lichess_history()
    monkeypatch.setattr(player, "fetch_lichess", lambda user, n, on_progress=None: history)
    at = app(src="lichess", user=f"tester{colorblind}", n="1000", cb=colorblind)
    at.switch_page("player.py")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    assert at.metric[2].value == "400"  # games
    assert "net wins" in at.markdown[0].value + at.markdown[1].value
