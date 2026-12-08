"""Streaming PGN parsing.

We deliberately do NOT use python-chess here: it validates every move on a board, which is
~100x slower than we need for header-level ingestion of tens of millions of games. Move
validation / board replay belongs to a later, move-level stage.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime

COMMENT_RE = re.compile(r"\{[^}]*\}")
DOTS_RE = re.compile(r"\.+")
RESULT_TOKENS = frozenset({"1-0", "0-1", "1/2-1/2", "*"})

# Headers we map to typed columns. Anything else is counted (schema-drift detection).
KNOWN_HEADERS = frozenset(
    {
        "Event", "Site", "Date", "Round", "White", "Black", "Result", "UTCDate", "UTCTime",
        "WhiteElo", "BlackElo", "WhiteRatingDiff", "BlackRatingDiff", "WhiteTitle",
        "BlackTitle", "ECO", "Opening", "TimeControl", "Termination", "Variant",
    }
)  # fmt: skip


@dataclass
class RawGame:
    headers: dict[str, str]
    movetext: str


@dataclass
class ParseStats:
    games: int = 0
    unknown_headers: dict[str, int] = field(default_factory=dict)
    malformed_lines: int = 0


def iter_games(lines: Iterable[str], stats: ParseStats | None = None) -> Iterator[RawGame]:
    """Yield games from a stream of PGN lines, holding only one game in memory."""
    headers: dict[str, str] = {}
    moves: list[str] = []

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("["):
            if moves:  # a header after movetext => the previous game is complete
                yield RawGame(headers, " ".join(moves))
                headers, moves = {}, []
            # [Key "Value"]  -- plain string ops: ~5x faster than a regex on every line
            key, sep, value = line[1:].partition(' "')
            if sep and value.endswith('"]'):
                value = value[:-2]
                headers[key] = value.replace('\\"', '"') if "\\" in value else value
            elif stats is not None:
                stats.malformed_lines += 1
        else:
            moves.append(line)

    if headers or moves:
        yield RawGame(headers, " ".join(moves))


def _int_or_none(value: str | None) -> int | None:
    if value is None or value in ("", "?", "-"):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _parse_played_at(date: str | None, time: str | None) -> datetime | None:
    """'2012.12.31' + '23:01:03' -> aware UTC datetime. Slicing beats strptime ~10x."""
    if not date or "?" in date:
        return None
    t = time if time and "?" not in time else "00:00:00"
    try:
        return datetime(
            int(date[0:4]), int(date[5:7]), int(date[8:10]),
            int(t[0:2]), int(t[3:5]), int(t[6:8]), tzinfo=UTC,
        )  # fmt: skip
    except ValueError:
        return None


def _parse_time_control(tc: str | None) -> tuple[int | None, int | None]:
    """'600+8' -> (600, 8). '-' (correspondence / unlimited) -> (None, None)."""
    if not tc or "+" not in tc:
        return None, None
    base, _, inc = tc.partition("+")
    return _int_or_none(base), _int_or_none(inc)


def count_plies(movetext: str) -> int:
    """Number of half-moves. SAN moves never contain '.', so every run of dots outside
    comments is a move number ('1.' or '1...'). Everything stays in C-level string ops."""
    if "{" in movetext:
        movetext = COMMENT_RE.sub(" ", movetext)
    tokens = movetext.split()
    plies = len(tokens) - len(DOTS_RE.findall(movetext))
    if tokens and tokens[-1] in RESULT_TOKENS:
        plies -= 1
    return plies


def to_record(game: RawGame, stats: ParseStats | None = None) -> dict:
    h = game.headers
    if stats is not None:
        stats.games += 1
        for key in h.keys() - KNOWN_HEADERS:
            stats.unknown_headers[key] = stats.unknown_headers.get(key, 0) + 1

    site = h.get("Site", "")
    base, inc = _parse_time_control(h.get("TimeControl"))
    return {
        "game_id": site.rsplit("/", 1)[-1] if site else None,
        "event": h.get("Event"),
        "site": site or None,
        "played_at": _parse_played_at(h.get("UTCDate"), h.get("UTCTime")),
        "white": h.get("White"),
        "black": h.get("Black"),
        "result": h.get("Result"),
        "white_elo": _int_or_none(h.get("WhiteElo")),
        "black_elo": _int_or_none(h.get("BlackElo")),
        "white_rating_diff": _int_or_none(h.get("WhiteRatingDiff")),
        "black_rating_diff": _int_or_none(h.get("BlackRatingDiff")),
        "white_title": h.get("WhiteTitle"),
        "black_title": h.get("BlackTitle"),
        "eco": h.get("ECO"),
        "opening": h.get("Opening"),
        "time_control": h.get("TimeControl"),
        "base_seconds": base,
        "increment_seconds": inc,
        "termination": h.get("Termination"),
        "ply_count": count_plies(game.movetext),
        "has_clock": "%clk" in game.movetext,
        "has_eval": "%eval" in game.movetext,
        "movetext": game.movetext,
    }
