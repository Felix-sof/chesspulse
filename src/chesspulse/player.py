"""One player's games from the Lichess or chess.com public APIs, normalized to one table.

Both sites give a player's full history for free, but in different shapes:

- Lichess streams every game as NDJSON from one endpoint, with the rating *before* the game and
  the exact rating change (``ratingDiff``). Throttled by Lichess to ~20 games/s anonymously.
- chess.com serves one JSON document per month (``/games/archives`` lists them), with the rating
  *after* the game and no rating change; we derive it from consecutive games of the same speed.
  Requests must be serial: parallel ones get 429.

Everything downstream (the dashboard's player report) only sees ``normalize_*``'s output, one
row per game from the player's point of view. The analysis helpers at the bottom are plain
pandas so they are unit-testable without network access.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

import httpx
import pandas as pd

USER_AGENT = "chesspulse/0.1 (personal chess analytics)"
SOURCES = ("lichess", "chesscom")
LICHESS_SPEEDS = "ultraBullet,bullet,blitz,rapid,classical,correspondence"
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,29}$")

COLUMNS = [
    "source", "game_id", "url", "played_at", "speed", "color", "opponent", "rating_before",
    "rating_after", "rating_diff", "opp_rating", "score", "result", "ending", "eco",
    "opening_name", "opening_family",
]  # fmt: skip


class PlayerError(Exception):
    """A user-facing problem: unknown player, rate limit, bad username."""


def validate_username(user: str) -> str:
    user = user.strip()
    if not USERNAME_RE.match(user):
        raise PlayerError("Usernames are 2–30 letters, digits, '_' or '-'.")
    return user


# --------------------------------------------------------------------------- fetching
def _client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(30, read=120),
        follow_redirects=True,
    )


def _check(r: httpx.Response, user: str, site: str) -> None:
    if r.status_code == 404:
        raise PlayerError(f"No {site} player called '{user}'.")
    if r.status_code == 429:
        raise PlayerError(f"{site} is rate limiting us. Wait a minute and try again.")
    r.raise_for_status()


def fetch_lichess(
    user: str, max_games: int = 1000, on_progress: Callable[[int], None] | None = None
) -> list[dict]:
    """The player's latest rated standard games, newest first (one streamed request)."""
    user = validate_username(user)
    params = {"max": max_games, "rated": "true", "perfType": LICHESS_SPEEDS,
              "opening": "true", "moves": "false"}  # fmt: skip
    games: list[dict] = []
    with _client() as c, c.stream(
        "GET", f"https://lichess.org/api/games/user/{user}",
        params=params, headers={"Accept": "application/x-ndjson"},
    ) as r:  # fmt: skip
        if r.status_code >= 400:
            r.read()
            _check(r, user, "Lichess")
        for line in r.iter_lines():
            if line.strip():
                games.append(json.loads(line))
                if on_progress and len(games) % 50 == 0:
                    on_progress(len(games))
    return games


def fetch_chesscom(
    user: str, max_games: int = 1000, on_progress: Callable[[int], None] | None = None
) -> list[dict]:
    """The player's latest rated standard games, newest month first, one request at a time."""
    user = validate_username(user).lower()
    games: list[dict] = []
    with _client() as c:
        r = c.get(f"https://api.chess.com/pub/player/{user}/games/archives")
        _check(r, user, "chess.com")
        for month_url in reversed(r.json().get("archives", [])):
            m = c.get(month_url)
            _check(m, user, "chess.com")
            month = [g for g in m.json().get("games", [])
                     if g.get("rules") == "chess" and g.get("rated")]  # fmt: skip
            games.extend(sorted(month, key=lambda g: g.get("end_time", 0), reverse=True))
            if on_progress:
                on_progress(min(len(games), max_games))
            if len(games) >= max_games:
                break
    return games[:max_games]


# --------------------------------------------------------------------------- normalizing
def _family(opening_name: str | None) -> str | None:
    # same rule as dbt's dim_openings: the part before the first ':'
    return opening_name.split(":", 1)[0].strip() if opening_name else None


LICHESS_ENDINGS = {"outoftime": "Time forfeit", "timeout": "Abandoned", "noStart": "Abandoned"}


def normalize_lichess(games: Iterable[dict], user: str) -> pd.DataFrame:
    me_id = user.strip().lower()
    rows = []
    for g in games:
        players = g.get("players", {})
        white_id = players.get("white", {}).get("user", {}).get("id")
        color = "white" if white_id == me_id else "black"
        me, opp = players.get(color, {}), players.get("black" if color == "white" else "white", {})
        if "rating" not in me or "rating" not in opp:
            continue  # games against the AI or anonymous players
        winner = g.get("winner")
        score = 0.5 if winner is None else float(winner == color)
        diff = me.get("ratingDiff")
        opening = g.get("opening") or {}
        rows.append({
            "source": "lichess",
            "game_id": g["id"],
            "url": f"https://lichess.org/{g['id']}",
            "played_at": datetime.fromtimestamp(g.get("lastMoveAt", g["createdAt"]) / 1000, UTC),
            "speed": "ultrabullet" if g["speed"] == "ultraBullet" else g["speed"],
            "color": color,
            "opponent": opp.get("user", {}).get("name"),
            "rating_before": me["rating"],
            "rating_after": me["rating"] + diff if diff is not None else None,
            "rating_diff": diff,
            "opp_rating": opp["rating"],
            "score": score,
            "ending": LICHESS_ENDINGS.get(g.get("status"), "Normal"),
            "eco": opening.get("eco"),
            "opening_name": opening.get("name"),
        })  # fmt: skip
    return _finish(rows)


# chess.com reports a result code per side; the loser's code says how the game ended.
CHESSCOM_DRAWS = {"agreed", "repetition", "stalemate", "insufficient", "50move",
                  "timevsinsufficient"}  # fmt: skip
CHESSCOM_SPEEDS = {"daily": "correspondence"}
_MOVE_TOKEN = re.compile(r"-?\d+\.|\.\.\.")


def _chesscom_opening(eco_url: str | None) -> str | None:
    """'…/openings/Sicilian-Defense-Kan-Knight-Variation...7.O-O' -> 'Sicilian Defense Kan …'."""
    if not eco_url or "/openings/" not in eco_url:
        return None
    slug = _MOVE_TOKEN.split(eco_url.rsplit("/", 1)[-1], maxsplit=1)[0]
    return slug.replace("-", " ").strip() or None


def normalize_chesscom(games: Iterable[dict], user: str) -> pd.DataFrame:
    me_id = user.strip().lower()
    rows = []
    for g in games:
        color = "white" if g["white"]["username"].lower() == me_id else "black"
        me, opp = g[color], g["black" if color == "white" else "white"]
        if me["result"] == "win":
            score = 1.0
        elif me["result"] in CHESSCOM_DRAWS:
            score = 0.5
        else:
            score = 0.0
        how = opp["result"] if score == 1.0 else me["result"]
        ending = {"timeout": "Time forfeit", "timevsinsufficient": "Time forfeit",
                  "abandoned": "Abandoned"}.get(how, "Normal")  # fmt: skip
        eco = re.search(r'\[ECO "([A-E]\d\d)"\]', g.get("pgn", ""))
        rows.append({
            "source": "chesscom",
            "game_id": g.get("uuid") or g["url"],
            "url": g["url"],
            "played_at": datetime.fromtimestamp(g["end_time"], UTC),
            "speed": CHESSCOM_SPEEDS.get(g["time_class"], g["time_class"]),
            "color": color,
            "opponent": opp["username"],
            "rating_before": None,  # derived below from the previous game of the same speed
            "rating_after": me["rating"],
            "rating_diff": None,
            "opp_rating": opp["rating"],
            "score": score,
            "ending": ending,
            "eco": eco.group(1) if eco else None,
            "opening_name": _chesscom_opening(g.get("eco")),
        })  # fmt: skip
    df = _finish(rows)
    if not df.empty:
        prev = df.groupby("speed")["rating_after"].shift(1)
        df["rating_before"] = prev
        df["rating_diff"] = df["rating_after"] - prev
    return df


def _finish(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=[c for c in COLUMNS if c not in ("result", "opening_family")])
    df["result"] = df["score"].map({1.0: "win", 0.5: "draw", 0.0: "loss"})
    df["opening_family"] = df["opening_name"].map(_family)
    df = df.drop_duplicates("game_id").sort_values("played_at", kind="stable")
    for c in ("rating_before", "rating_after", "rating_diff", "opp_rating"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    return df[COLUMNS].reset_index(drop=True)


def load_player(
    source: str, user: str, max_games: int = 1000,
    on_progress: Callable[[int], None] | None = None,
) -> pd.DataFrame:  # fmt: skip
    if source == "lichess":
        return normalize_lichess(fetch_lichess(user, max_games, on_progress), user)
    if source == "chesscom":
        return normalize_chesscom(fetch_chesscom(user, max_games, on_progress), user)
    raise ValueError(f"unknown source {source!r}")


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", name.lower().replace("-", " ")).strip()


def harmonize_families(df: pd.DataFrame, catalog: pd.DataFrame) -> pd.DataFrame:
    """Map chess.com opening names onto the Lichess families the population marts use.

    ``catalog`` has columns eco, opening_family (one row per Lichess opening). chess.com names
    are matched by the longest Lichess family that prefixes them ("Queens Gambit Declined
    Exchange" -> "Queen's Gambit Declined"); failing that, the ECO code's most common family.
    """
    if df.empty or not (df["source"] == "chesscom").any():
        return df
    families = sorted(catalog["opening_family"].dropna().unique(), key=len, reverse=True)
    normed = [(_norm(f), f) for f in families]
    by_eco = catalog.groupby("eco")["opening_family"].agg(lambda s: s.mode().iat[0]).to_dict()

    def match(row) -> str | None:
        name = _norm(row["opening_name"] or "")
        for n, fam in normed:
            if n and (name == n or name.startswith(n + " ")):
                return fam
        return by_eco.get(row["eco"])

    df = df.copy()
    cc = df["source"] == "chesscom"
    df.loc[cc, "opening_family"] = df.loc[cc].apply(match, axis=1)
    return df


# --------------------------------------------------------------------------- analysis
def expected_score(rating: float, opp_rating: float) -> float:
    """The Elo formula: the score a player 'should' get against this opponent."""
    return 1 / (1 + 10 ** ((opp_rating - rating) / 400))


def add_context(df: pd.DataFrame, session_gap_minutes: int = 30) -> pd.DataFrame:
    """Per-game features: expected score, opponent gap bucket, sessions, previous result."""
    df = df.sort_values("played_at", kind="stable").copy()
    mine = df["rating_before"].fillna(df["rating_after"])
    df["expected"] = [expected_score(r, o) for r, o in zip(mine, df["opp_rating"], strict=True)]
    gap = (df["opp_rating"] - mine).clip(-400, 400)
    df["opp_gap"] = (gap / 100).round().astype("Int64") * 100  # -400 … +400, opponent minus me
    # a session = games of one speed less than `session_gap_minutes` apart
    new = df.groupby("speed")["played_at"].diff() > pd.Timedelta(minutes=session_gap_minutes)
    df["session_id"] = new.groupby(df["speed"]).cumsum()
    df["game_in_session"] = df.groupby(["speed", "session_id"]).cumcount() + 1
    df["prev_result"] = df.groupby(["speed", "session_id"])["result"].shift(1)
    return df


def milestone(df: pd.DataFrame, recent: int = 100) -> dict:
    """How far the next 100-point mark is, and what it takes to get there.

    Uses the player's own recent rating changes: the typical gain from a win and loss from a
    loss (medians, robust to the odd provisional-rating jump) and the average change per game.
    """
    d = df.dropna(subset=["rating_after"]).sort_values("played_at")
    current = float(d["rating_after"].iloc[-1])
    target = (math.floor(current / 100) + 1) * 100
    gap = target - current
    last = d.dropna(subset=["rating_diff"]).tail(recent)
    win = last.loc[last["result"] == "win", "rating_diff"]
    loss = last.loc[last["result"] == "loss", "rating_diff"]
    gain = float(win.median()) if len(win) else float("nan")
    cost = float(-loss.median()) if len(loss) else float("nan")
    per_game = float(last["rating_diff"].mean()) if len(last) else float("nan")
    out = {
        "current": current,
        "peak": float(d["rating_after"].max()),
        "target": target,
        "gap": gap,
        "gain_per_win": gain,
        "cost_per_loss": cost,
        "per_game": per_game,
        "recent_games": len(last),
        "net_wins": math.ceil(gap / gain) if gain > 0 else None,
        # among decisive games, the win share at which rating stands still
        "break_even_win_share": cost / (gain + cost) if gain > 0 and cost > 0 else None,
        "games_at_current_pace": math.ceil(gap / per_game) if per_game > 0 else None,
    }
    decisive = last[last["result"] != "draw"]
    out["win_share"] = float((decisive["result"] == "win").mean()) if len(decisive) else None
    return out
