from datetime import UTC, datetime

from chesspulse.pgn import ParseStats, count_plies, iter_games, to_record

SAMPLE = """\
[Event "Rated Classical game"]
[Site "https://lichess.org/j1dkb5dw"]
[White "BFG9k"]
[Black "mamalak"]
[Result "1-0"]
[UTCDate "2012.12.31"]
[UTCTime "23:01:03"]
[WhiteElo "1639"]
[BlackElo "1403"]
[WhiteRatingDiff "+5"]
[BlackRatingDiff "-8"]
[ECO "C00"]
[Opening "French Defense: Normal Variation"]
[TimeControl "600+8"]
[Termination "Normal"]

1. e4 e6 2. d4 b6 3. a3 Bb7 4. Nc3 Nh6 5. Bxh6 gxh6 6. Be2 Qg5 7. Bg4 h5 8. Nf3 Qg6 9. Nh4 Qg5 10. Bxh5 Qxh4 11. Qf3 Kd8 12. Qxf7 Nc6 13. Qe8# 1-0

[Event "Rated Correspondence game"]
[Site "https://lichess.org/abcd1234"]
[White "anon"]
[Black "someone"]
[Result "0-1"]
[UTCDate "2020.05.01"]
[UTCTime "10:00:00"]
[WhiteElo "?"]
[BlackElo "1500"]
[WhiteTitle "BOT"]
[TimeControl "-"]
[Termination "Time forfeit"]
[Mystery "x"]

1. e4 { [%eval 0.17] [%clk 0:03:00] } 1... c5 { [%eval 0.19] [%clk 0:03:00] } 0-1
"""


def parse_all(text: str):
    stats = ParseStats()
    records = [to_record(g, stats) for g in iter_games(text.splitlines(), stats)]
    return records, stats


def test_splits_games_and_types_fields():
    records, stats = parse_all(SAMPLE)
    assert stats.games == 2
    first, second = records

    assert first["game_id"] == "j1dkb5dw"
    assert first["played_at"] == datetime(2012, 12, 31, 23, 1, 3, tzinfo=UTC)
    assert (first["white_elo"], first["black_elo"]) == (1639, 1403)
    assert (first["white_rating_diff"], first["black_rating_diff"]) == (5, -8)
    assert (first["base_seconds"], first["increment_seconds"]) == (600, 8)
    assert first["ply_count"] == 25
    assert not first["has_clock"] and not first["has_eval"]

    assert second["white_elo"] is None  # "?" -> NULL, not 0
    assert second["white_title"] == "BOT"
    assert (second["base_seconds"], second["increment_seconds"]) == (None, None)
    assert second["has_clock"] and second["has_eval"]
    assert second["ply_count"] == 2


def test_unknown_headers_are_counted_for_schema_drift():
    _, stats = parse_all(SAMPLE)
    assert stats.unknown_headers == {"Mystery": 1}


def test_count_plies_ignores_comments_numbers_and_result():
    assert count_plies("1. e4 { [%clk 0:01:00] } 1... e5 2. Nf3 1/2-1/2") == 3
    assert count_plies("0-1") == 0
