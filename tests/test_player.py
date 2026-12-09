"""Player report logic, offline: API payloads in the shape Lichess / chess.com return them."""

import pandas as pd
import pytest

from chesspulse.player import (
    PlayerError,
    add_context,
    expected_score,
    harmonize_families,
    milestone,
    normalize_chesscom,
    normalize_lichess,
    validate_username,
)


def lichess_game(i, me_white, winner, my_rating, diff, opp_rating, status="resign", opening=None):
    me = {"user": {"name": "Me", "id": "me"}, "rating": my_rating, "ratingDiff": diff}
    opp = {"user": {"name": f"opp{i}", "id": f"opp{i}"}, "rating": opp_rating}
    g = {
        "id": f"g{i}", "rated": True, "speed": "blitz", "createdAt": 1_700_000_000_000 + i * 600_000,
        "lastMoveAt": 1_700_000_000_000 + i * 600_000 + 300_000, "status": status,
        "players": {"white": me if me_white else opp, "black": opp if me_white else me},
        "opening": {"eco": "B32", "name": opening or "Sicilian Defense: Open"},
    }  # fmt: skip
    if winner:
        g["winner"] = winner
    return g


def chesscom_game(i, me_white, my_result, opp_result, my_rating, opp_rating, eco_url):
    me = {"username": "Me", "rating": my_rating, "result": my_result}
    opp = {"username": f"opp{i}", "rating": opp_rating, "result": opp_result}
    return {
        "uuid": f"u{i}", "url": f"https://www.chess.com/game/live/{i}", "end_time": 1_700_000_000 + i,
        "time_class": "blitz", "rules": "chess", "rated": True, "eco": eco_url,
        "pgn": '[Event "Live Chess"]\n[ECO "D35"]\n',
        "white": me if me_white else opp, "black": opp if me_white else me,
    }  # fmt: skip


def test_normalize_lichess_takes_the_players_side():
    df = normalize_lichess([
        lichess_game(0, True, "white", 1500, 6, 1490),
        lichess_game(1, False, "white", 1506, -7, 1520, status="outoftime"),
        lichess_game(2, False, None, 1499, 0, 1500, status="draw"),
    ], "ME")  # fmt: skip
    assert df["color"].tolist() == ["white", "black", "black"]
    assert df["result"].tolist() == ["win", "loss", "draw"]
    assert df["rating_after"].tolist() == [1506, 1499, 1499]
    assert df["ending"].tolist() == ["Normal", "Time forfeit", "Normal"]
    assert df["opening_family"].iat[0] == "Sicilian Defense"


def test_normalize_chesscom_derives_rating_changes():
    url = "https://www.chess.com/openings/Queens-Gambit-Declined-Exchange-Variation...5.Bg5"
    df = normalize_chesscom([
        chesscom_game(2, False, "timeout", "win", 1290, 1300, url),
        chesscom_game(1, True, "win", "resigned", 1308, 1300, url),
        chesscom_game(3, True, "agreed", "agreed", 1288, 1250, url),
    ], "me")  # fmt: skip
    assert df["game_id"].tolist() == ["u1", "u2", "u3"]  # sorted by time
    assert df["result"].tolist() == ["win", "loss", "draw"]
    assert df["ending"].tolist() == ["Normal", "Time forfeit", "Normal"]
    assert df["rating_diff"].tolist()[1:] == [-18, -2]
    assert pd.isna(df["rating_diff"].iat[0])
    assert df["opening_name"].iat[0] == "Queens Gambit Declined Exchange Variation"
    assert df["eco"].iat[0] == "D35"


def test_harmonize_maps_chesscom_names_to_lichess_families():
    df = pd.DataFrame({"source": ["chesscom"] * 2, "eco": ["D35", "A00"],
                       "opening_name": ["Queens Gambit Declined Exchange Variation", "Weird"],
                       "opening_family": [None, None]})  # fmt: skip
    catalog = pd.DataFrame({"eco": ["D35", "D30", "A00"],
                            "opening_family": ["Queen's Gambit Declined", "Queen's Gambit",
                                               "Polish Opening"]})  # fmt: skip
    out = harmonize_families(df, catalog)
    # longest prefix wins over "Queen's Gambit"; no match falls back to the ECO's family
    assert out["opening_family"].tolist() == ["Queen's Gambit Declined", "Polish Opening"]


def test_milestone_counts_net_wins_from_own_rating_changes():
    games = []
    rating = 1460
    for i in range(40):  # alternating +8 / -6, ending at 1500
        diff = 8 if i % 2 == 0 else -6
        games.append(lichess_game(i, True, "white" if diff > 0 else "black", rating, diff, rating))
        rating += diff
    m = milestone(add_context(normalize_lichess(games, "me")))
    assert m["current"] == 1500 and m["target"] == 1600
    assert (m["gain_per_win"], m["cost_per_loss"]) == (8, 6)
    assert m["net_wins"] == 13  # ceil(100 / 8)
    assert m["break_even_win_share"] == pytest.approx(6 / 14)
    assert m["games_at_current_pace"] == 100  # +1 per game on average


def test_add_context_splits_sessions():
    games = [lichess_game(i, True, "white", 1500, 5, 1500) for i in range(3)]
    games.append(lichess_game(20, True, None, 1515, 0, 1700, status="draw"))  # 3+ hours later
    d = add_context(normalize_lichess(games, "me"))
    assert d["game_in_session"].tolist() == [1, 2, 3, 1]
    assert d["prev_result"].isna().tolist() == [True, False, False, True]
    assert d["opp_gap"].tolist() == [0, 0, 0, 200]
    assert d["expected"].iat[-1] == pytest.approx(expected_score(1515, 1700))


@pytest.mark.parametrize("bad", ["", "a", "../etc", "x" * 31, "name with space"])
def test_validate_username_rejects_bad_input(bad):
    with pytest.raises(PlayerError):
        validate_username(bad)
