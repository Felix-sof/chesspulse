"""Player report: one player's recent rated games, measured three ways.

1. Against their own numbers: rating trend, the next 100-point mark and what it takes in wins.
2. Against the Elo formula: the score they *should* have got against those opponents.
3. Against the population: Lichess players at the same rating, from the dbt analytics marts.

Games come live from the public Lichess / chess.com APIs (src/chesspulse/player.py) and are
cached in memory for 30 minutes; nothing is written to the lake or the warehouse.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import altair as alt
import duckdb
import httpx
import pandas as pd
import streamlit as st
from common import colorblind_toggle
from theme import SPEED_ORDER, configure

from chesspulse.player import PlayerError, add_context, harmonize_families, load_player, milestone

DB_PATH = Path(os.getenv("DUCKDB_PATH", Path(__file__).resolve().parents[1] / "warehouse" /
                         "chesspulse.duckdb"))  # fmt: skip
SOURCES = {"lichess": "Lichess", "chesscom": "chess.com"}
SIZES = [300, 1000, 2000]
MIN_GAMES = 10  # smallest group a chart bar or row is drawn for
TIP_MIN = 20  # smallest sample a piece of advice may rest on


@st.cache_data(ttl=600, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        return con.execute(sql, list(params)).df()


@st.cache_data(ttl=1800, show_spinner=False, max_entries=20)
def games_for(source: str, user: str, n: int) -> pd.DataFrame:
    return load_player(source, user, n)


def pp(x: float) -> str:
    return f"{x * 100:+.1f} pp"


# --------------------------------------------------------------------------- lookup form
st.title("Player report")
st.caption(
    "Your recent rated games, measured against the Elo formula and against Lichess players at "
    "your rating. Games come from the public Lichess and chess.com APIs and are not stored."
)

qp = st.query_params
src0 = qp.get("src") if qp.get("src") in SOURCES else "lichess"
user0 = qp.get("user", "")
n0 = int(qp["n"]) if qp.get("n", "").isdigit() and int(qp["n"]) in SIZES else 1000

left, right = st.columns([4, 0.8], gap="large", vertical_alignment="bottom")
with left, st.form("lookup", border=False, enter_to_submit=True):
    c1, c2, c3, c4 = st.columns([1.1, 2, 1, 0.7], vertical_alignment="bottom")
    source = c1.segmented_control("Site", list(SOURCES), default=src0,
                                  format_func=SOURCES.get) or src0  # fmt: skip
    user = c2.text_input("Username", value=user0, placeholder="e.g. thibault").strip()
    n = c3.selectbox("Latest games", SIZES, index=SIZES.index(n0), format_func="{:,}".format)
    if c4.form_submit_button("Analyze", type="primary", width="stretch"):
        st.query_params.update(src=source, user=user, n=str(n))
with right:
    theme = colorblind_toggle()

if not user:
    st.info(
        "Enter a Lichess or chess.com username. The report shows your rating trend, how many "
        "wins the next 100-point mark takes, where you gain and lose points, and how you "
        "compare with Lichess players at your rating."
    )
    st.stop()

wait = "Lichess sends about 20 games per second" if source == "lichess" else "one month at a time"
try:
    with st.spinner(f"Fetching up to {n:,} games from {SOURCES[source]} ({wait})…"):
        games = games_for(source, user, n)
except PlayerError as e:
    st.error(str(e))
    st.stop()
except httpx.HTTPError as e:
    st.error(f"Could not reach {SOURCES[source]}: {e}")
    st.stop()
if games.empty:
    st.warning(f"'{user}' has no rated standard games on {SOURCES[source]}.")
    st.stop()

have_pop = DB_PATH.exists()
if have_pop:
    games = harmonize_families(games, query("select eco, opening_family from core.dim_openings"))

counts = games["speed"].value_counts()
speeds = [s for s in SPEED_ORDER if s in counts.index]
speed = st.pills("Speed", speeds, default=counts.idxmax(),
                 format_func=lambda s: f"{s} · {counts[s]:,}") or counts.idxmax()  # fmt: skip
d = add_context(games[games["speed"] == speed])
if d["rating_after"].notna().sum() < 2:
    st.warning("Not enough rated games at this speed yet.")
    st.stop()

# --------------------------------------------------------------------------- numbers
m = milestone(d)
band = min(max(math.floor(m["current"] / 200) * 200, 800), 2200)
band_text = "2200+" if band == 2200 else f"{band}–{band + 199}"
first, last = d["played_at"].iloc[0], d["played_at"].iloc[-1]
start_rating = d["rating_before"].dropna().iloc[0] if d["rating_before"].notna().any() else None
score, expected = d["score"].mean(), d["expected"].mean()
d["edge"] = d["score"] - d["expected"]  # above 0 = beat the Elo expectation


def by(col: str, order: list | None = None) -> pd.DataFrame:
    """Score and score-vs-expectation per group, groups under MIN_GAMES dropped."""
    g = d.groupby(col, observed=True).agg(games=("score", "size"), score=("score", "mean"),
                                         edge=("edge", "mean")).reset_index()  # fmt: skip
    g = g[g["games"] >= MIN_GAMES]
    if order:
        g[col] = pd.Categorical(g[col], order, ordered=True)
        g = g.sort_values(col)
    return g


# Population benchmarks at the player's band (Lichess sample in the warehouse).
pop_white = pop_time_loss = None
pop_gap: dict[int, float] = {}
pop_open = pd.DataFrame(columns=["opening_family", "pop_white", "pop_games"])
if have_pop:
    P = (speed, band)
    r = query("""select sum(white_wins + 0.5 * draws) / sum(games) w
                 from analytics.mart_results_by_elo_band
                 where speed = ? and elo_band = ?""", P)  # fmt: skip
    pop_white = r["w"].iat[0] if len(r) and pd.notna(r["w"].iat[0]) else None
    r = query("""select sum(games) filter (where termination = 'Time forfeit') / sum(games) t
                 from analytics.mart_game_endings
                 where speed = ? and elo_band = ? and winner <> 'draw'""", P)  # fmt: skip
    pop_time_loss = r["t"].iat[0] if len(r) and pd.notna(r["t"].iat[0]) else None
    # favorite's score per gap, 50-point buckets folded into our 100-point ones
    g = query("""select least(ceil(rating_gap / 100.0) * 100, 400)::int b,
                        sum(actual_score_sum)::double / sum(games) fav
                 from analytics.mart_rating_gap_outcomes where speed = ? and elo_band = ?
                 group by 1 having sum(games) >= 30""", P)  # fmt: skip
    fav = dict(zip(g["b"], g["fav"], strict=True))
    for b, s in fav.items():  # opp_gap > 0: the opponent is stronger, so we're the underdog
        pop_gap[b] = 0.5 if b == 0 else 1 - s
        pop_gap[-b] = 0.5 if b == 0 else s
    pop_open = query("""select opening_family, sum(white_score_sum)::double / sum(games) pop_white,
                               sum(games) pop_games
                        from analytics.mart_opening_performance where speed = ? and elo_band = ?
                        group by 1 having sum(games) >= 30""", P)  # fmt: skip

gap = by("opp_gap")
colors = by("color", ["white", "black"])
openings = d.assign(opening_family=d["opening_family"].fillna("Unknown")).groupby(
    ["color", "opening_family"]).agg(games=("score", "size"), score=("score", "mean"),
                                     edge=("edge", "mean")).reset_index()  # fmt: skip
openings = openings[openings["games"] >= 5].merge(pop_open, on="opening_family", how="left")
openings["typical"] = openings["pop_white"].where(openings["color"] == "white",
                                                  1 - openings["pop_white"])  # fmt: skip
openings["typical"] = pd.to_numeric(openings["typical"], errors="coerce")
openings["vs_typical"] = openings["score"] - openings["typical"]
openings = openings.sort_values("games", ascending=False)
losses = d[d["result"] == "loss"]
time_loss = (losses["ending"] == "Time forfeit").mean() if len(losses) else None
decisive = d[d["result"] != "draw"]
time_share = (decisive["ending"] == "Time forfeit").mean() if len(decisive) else None
PREV = {"win": "After a win", "draw": "After a draw", "loss": "After a loss"}
d["prev_label"] = d["prev_result"].map(PREV).fillna("First game of a session")
after = by("prev_label", ["First game of a session", *PREV.values()])
d["session_slot"] = d["game_in_session"].clip(upper=6).map(lambda i: "6+" if i == 6 else str(i))
slots = by("session_slot", ["1", "2", "3", "4", "5", "6+"])
tz = st.context.timezone or "UTC"
hour = d["played_at"].dt.tz_convert(tz).dt.hour
d["daypart"] = pd.cut(hour, [-1, 5, 11, 17, 23],
                      labels=["Night 0–6", "Morning 6–12", "Afternoon 12–18", "Evening 18–24"])
dayparts = by("daypart", ["Night 0–6", "Morning 6–12", "Afternoon 12–18", "Evening 18–24"])

# --------------------------------------------------------------------------- advice
tips: list[str] = []
if m["net_wins"]:
    tips.append(f"**{m['target']:.0f} is {m['gap']:.0f} points away**: about **{m['net_wins']} "
                f"net wins** at your usual +{m['gain_per_win']:.0f} per win.")  # fmt: skip
if m["break_even_win_share"] and m["win_share"] is not None:
    need, now = m["break_even_win_share"], m["win_share"]
    where = ("right on" if abs(now - need) < 0.02 else "above" if now > need else "below")
    tips.append(f"To climb you must win more than **{need:.0%}** of decisive games; lately you "
                f"win **{now:.0%}**, {where} that line.")  # fmt: skip
up, down = d[d["opp_gap"] >= 100], d[d["opp_gap"] <= -100]
if len(down) >= TIP_MIN and down["edge"].mean() < -0.03:
    tips.append(f"Against **lower-rated** players you score {pp(down['edge'].mean())} below "
                f"expectation ({len(down)} games). Those losses cost the most points: play them "
                "as carefully as games against stronger opponents.")  # fmt: skip
if len(up) >= TIP_MIN and up["edge"].mean() > 0.03:
    tips.append(f"Against **stronger** players you score {pp(up['edge'].mean())} above "
                "expectation: seek them out, each win there is worth more.")  # fmt: skip
if time_loss is not None and len(losses) >= TIP_MIN:
    typical = f" (typical at your level: {pop_time_loss:.0%} of decisive games)" if pop_time_loss \
        is not None else ""  # fmt: skip
    if time_loss >= 0.25 or (pop_time_loss is not None and time_loss > pop_time_loss + 0.05):
        tips.append(f"**{time_loss:.0%} of your losses are on time**{typical}. Spend less time "
                    "in the opening and keep a reserve for the endgame.")  # fmt: skip
a = after[after["games"] >= TIP_MIN].set_index("prev_label")["edge"]
if "After a loss" in a and "After a win" in a and a["After a win"] - a["After a loss"] > 0.04:
    tips.append(f"**After a loss** you score {pp(a['After a loss'])} vs expectation, against "
                f"{pp(a['After a win'])} after a win. Take a short break after a loss "
                "instead of queueing straight into the next game.")  # fmt: skip
s = slots[slots["games"] >= TIP_MIN].set_index("session_slot")["edge"]
late = d[d["game_in_session"] >= 5]
if len(late) >= TIP_MIN and "1" in s and late["edge"].mean() < s["1"] - 0.04:
    tips.append(f"From the **5th game of a session** on you score {pp(late['edge'].mean())} vs "
                f"expectation ({pp(s['1'])} in the first game). Shorter sessions should pay.")
known = openings.dropna(subset=["vs_typical"])
known = known[known["games"] >= 15]
if len(known):
    worst, best = known.loc[known["vs_typical"].idxmin()], known.loc[known["vs_typical"].idxmax()]
    if worst["vs_typical"] < -0.08:
        tips.append(f"Weakest opening: **{worst['opening_family']} as {worst['color']}**, "
                    f"{worst['score']:.0%} over {worst['games']} games vs {worst['typical']:.0%} "
                    "typical at your level. Study it or steer away from it.")  # fmt: skip
    if best["vs_typical"] > 0.08:
        tips.append(f"Strongest opening: **{best['opening_family']} as {best['color']}**, "
                    f"{best['score']:.0%} over {best['games']} games vs {best['typical']:.0%} "
                    "typical. Keep it in your repertoire.")  # fmt: skip
dp = dayparts[dayparts["games"] >= TIP_MIN].reset_index(drop=True)
if len(dp) >= 2:
    hi, lo = dp.loc[dp["edge"].idxmax()], dp.loc[dp["edge"].idxmin()]
    if hi["edge"] - lo["edge"] > 0.06:
        when = {"Night 0–6": "at night", "Morning 6–12": "in the morning",
                "Afternoon 12–18": "in the afternoon", "Evening 18–24": "in the evening"}
        tips.append(f"You play best **{when[hi['daypart']]}** ({pp(hi['edge'])}) and worst "
                    f"**{when[lo['daypart']]}** ({pp(lo['edge'])}), times in {tz}.")  # fmt: skip

# --------------------------------------------------------------------------- KPIs + advice
k = st.columns(5)
k[0].metric("Rating", f"{m['current']:.0f}",
            f"{m['current'] - start_rating:+.0f} over these games" if start_rating else None)
k[1].metric("Peak in these games", f"{m['peak']:.0f}")
k[2].metric("Games", f"{len(d):,}", help=f"{first:%d %b %Y} – {last:%d %b %Y}")
k[3].metric("Score", f"{score:.1%}",
            help="Wins count 1, draws ½. "
            + " · ".join(f"{r.title()} {(d['result'] == r).mean():.0%}"
                         for r in ("win", "draw", "loss")))  # fmt: skip
k[4].metric("vs Elo expectation", pp(score - expected),
            help="Your score minus what the Elo formula predicts against these opponents. "
            "Above zero: you beat your rating.")  # fmt: skip

with st.container(border=True):
    st.markdown("**What the numbers say**")
    st.markdown("\n".join(f"- {t}" for t in tips) if tips else
                "Not enough games yet for reliable advice; try a larger game count.")
caveats = []
if source == "chesscom":
    caveats.append("chess.com ratings run lower than Lichess ratings for the same strength, so "
                   "the population comparison is approximate. Rating changes are derived from "
                   "consecutive games.")  # fmt: skip
if have_pop:
    caveats.append(f"Population benchmark: rated {speed} Lichess games with an average rating of "
                   f"{band_text}, from the open-database months in the warehouse.")  # fmt: skip
else:
    caveats.append("Warehouse not built, so population benchmarks are hidden.")
st.caption(" ".join(caveats))


def show(chart: alt.TopLevelMixin) -> None:
    st.altair_chart(configure(chart, theme), theme=None, width="stretch")


# --------------------------------------------------------------------------- rating trend
st.subheader("Rating")
trend = d.dropna(subset=["rating_after"])[["played_at", "rating_after", "result", "opponent",
                                           "opp_rating"]]  # fmt: skip
hover = alt.selection_point(name="trend_hover", fields=["played_at"], nearest=True,
                            on="pointerover", clear="pointerout", empty=False)  # fmt: skip
base = alt.Chart(trend).encode(
    x=alt.X("played_at:T", title=None, axis=alt.Axis(tickCount=8, format="%d %b %Y")),
    y=alt.Y("rating_after:Q", title="Rating", scale=alt.Scale(zero=False)),
)
goal = pd.DataFrame({"y": [m["target"]], "label": [f"next mark {m['target']:.0f}"]})
show(alt.layer(
    base.mark_line(strokeWidth=2, color=theme.series_primary, interpolate="step-after"),
    alt.Chart(goal).mark_rule(color=theme.reference, strokeDash=[5, 4]).encode(y="y:Q"),
    alt.Chart(goal).mark_text(align="left", dy=-8, x=4, color=theme.text_secondary)
    .encode(y="y:Q", text="label:N"),
    base.mark_point(size=80, filled=True, color=theme.series_primary, stroke=theme.surface,
                    strokeWidth=2)
    .encode(opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=[alt.Tooltip("played_at:T", title="Played", format="%d %b %Y %H:%M"),
                     alt.Tooltip("rating_after:Q", title="Rating"),
                     alt.Tooltip("result:N", title="Result"),
                     alt.Tooltip("opponent:N", title="Opponent"),
                     alt.Tooltip("opp_rating:Q", title="Opponent rating")])
    .add_params(hover),
).properties(height=280))  # fmt: skip

st.markdown(
    f"A win gives you about **+{m['gain_per_win']:.0f}**, a loss costs about "
    f"**−{m['cost_per_loss']:.0f}** (medians of your last {m['recent_games']} games). "
    + (f"At your recent pace ({m['per_game']:+.1f} per game) {m['target']:.0f} is about "
       f"**{m['games_at_current_pace']} games** away."
       if m["games_at_current_pace"] else
       f"Your recent pace is {m['per_game']:+.1f} per game, so it will not get you to "
       f"{m['target']:.0f} on its own: the tips above are where the points are.")
)  # fmt: skip

# --------------------------------------------------------------------------- opponents
st.subheader("Against stronger and weaker opponents")
st.caption("Your score by the rating difference to your opponent, next to what the Elo formula "
           "predicts and what Lichess players at your rating actually score. Hover for values.")
series = {"score": "You", "expected": "Elo expectation", "typical": "Players at your level"}
# The two references span the whole range; "You" only where you have enough games.
grid = pd.DataFrame({"opp_gap": range(-400, 401, 100)})
grid["expected"] = 1 / (1 + 10 ** (grid["opp_gap"] / 400))  # Elo, from the gap alone
grid["typical"] = grid["opp_gap"].map(pop_gap)
gap = grid.merge(gap, on="opp_gap", how="left")
long = gap.melt(id_vars=["opp_gap", "games"], value_vars=list(series), var_name="series",
                value_name="value").dropna(subset=["value"]).replace({"series": series})
dom = [v for v in series.values() if v in set(long["series"])]
style = {"You": (theme.series_primary, [1, 0]), "Elo expectation": (theme.reference, [5, 4]),
         "Players at your level": (theme.reference, [1, 3])}  # fmt: skip
legend = alt.Legend(title=None, symbolType="stroke", symbolSize=300, symbolStrokeWidth=2)
gx = alt.X("opp_gap:Q", title="Opponent's rating minus yours",
           scale=alt.Scale(domain=[-400, 400]), axis=alt.Axis(values=list(range(-400, 401, 100))))
line = alt.Chart(long).encode(
    x=gx, y=alt.Y("value:Q", title="Score", axis=alt.Axis(format="%"), scale=alt.Scale(
        domain=[0, 1])),
    color=alt.Color("series:N", scale=alt.Scale(domain=dom, range=[style[s][0] for s in dom]),
                    legend=legend),
    strokeDash=alt.StrokeDash("series:N", scale=alt.Scale(domain=dom,
                              range=[style[s][1] for s in dom]), legend=legend),
)  # fmt: skip
gap_hover = alt.selection_point(name="gap_hover", fields=["opp_gap"], nearest=True,
                                on="pointerover", clear="pointerout", empty=False)  # fmt: skip
show(alt.layer(
    line.mark_line(strokeWidth=2),
    line.transform_filter(alt.datum.series == "You").mark_point(
        size=70, filled=True, opacity=1, stroke=theme.surface, strokeWidth=2),
    alt.Chart(gap).mark_rule(color=theme.axis).encode(
        x="opp_gap:Q", opacity=alt.condition(gap_hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("opp_gap:Q", title="Opponent minus you"),
                 alt.Tooltip("games:Q", title="Your games"),
                 alt.Tooltip("score:Q", title="Your score", format=".1%"),
                 alt.Tooltip("expected:Q", title="Elo expectation", format=".1%"),
                 alt.Tooltip("typical:Q", title="Players at your level", format=".1%")],
    ).add_params(gap_hover),
).properties(height=320))  # fmt: skip

# --------------------------------------------------------------------------- colors + openings
st.subheader("Colors and openings")
cc = st.columns(2)
for i, col in enumerate(["white", "black"]):
    row = colors[colors["color"] == col]
    if row.empty:
        continue
    typ = None if pop_white is None else (pop_white if col == "white" else 1 - pop_white)
    cc[i].metric(f"Score as {col}", f"{row['score'].iat[0]:.1%}",
                 pp(row["score"].iat[0] - typ) + " vs players at your level" if typ else None,
                 help=f"{row['games'].iat[0]} games")  # fmt: skip
table = openings.head(25)[["color", "opening_family", "games", "score", "typical", "vs_typical"]]
table = table.assign(score=table["score"] * 100, typical=table["typical"] * 100,
                     vs_typical=table["vs_typical"] * 100)
if table["typical"].isna().all():  # no benchmark at this rating: don't show empty columns
    table = table.drop(columns=["typical", "vs_typical"])
st.dataframe(
    table, hide_index=True, width="stretch",
    column_config={
        "color": st.column_config.TextColumn("Color"),
        "opening_family": st.column_config.TextColumn("Opening", width="large"),
        "games": st.column_config.NumberColumn("Games"),
        "score": st.column_config.ProgressColumn("Your score", format="%.0f%%", min_value=0,
                                                 max_value=100),
        "typical": st.column_config.ProgressColumn("Players at your level", format="%.0f%%",
                                                   min_value=0, max_value=100),
        "vs_typical": st.column_config.NumberColumn("Difference", format="%+.1f pp"),
    },
)  # fmt: skip
st.caption("Openings with at least 5 games. 'Players at your level' is that opening's score for "
           "the same color in the population benchmark.")

# --------------------------------------------------------------------------- habits
st.subheader("Habits")
st.caption("Score versus the Elo expectation, so stronger or weaker opponents don't skew it. "
           "Bars right of zero: better than your rating predicts.")


def edge_bars(df: pd.DataFrame, field: str, title: str) -> alt.Chart:
    """Horizontal bars of score-vs-expectation around a zero rule; the value sits at the bar's
    end (outside, on the side it points to) and the sample size in the category label."""
    df = df.assign(cat=[f"{c}  ({g})" for c, g in zip(df[field].astype(str), df["games"],
                                                         strict=True)],
                   label=df["edge"].map(lambda v: f"{v * 100:+.1f}"))  # fmt: skip
    lim = max(0.08, float(df["edge"].abs().max()) * 1.35)
    enc = alt.Chart(df).encode(
        y=alt.Y("cat:N", sort=df["cat"].tolist(), title=None),
        x=alt.X("edge:Q", title="Score vs expectation (games in brackets)",
                scale=alt.Scale(domain=[-lim, lim]), axis=alt.Axis(format="+.0%", tickCount=5)),
        tooltip=[alt.Tooltip(f"{field}:N", title=title),
                 alt.Tooltip("games:Q", title="Games"),
                 alt.Tooltip("score:Q", title="Score", format=".1%"),
                 alt.Tooltip("edge:Q", title="vs expectation", format="+.1%")],
    )  # fmt: skip
    text = dict(color=theme.text_secondary, fontSize=11)
    return alt.layer(
        enc.mark_bar(color=theme.series_primary, cornerRadiusEnd=4, height=16),
        alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=theme.axis).encode(x="x:Q"),
        enc.transform_filter(alt.datum.edge >= 0).mark_text(align="left", dx=5, **text)
        .encode(text="label:N"),
        enc.transform_filter(alt.datum.edge < 0).mark_text(align="right", dx=-5, **text)
        .encode(text="label:N"),
    ).properties(title=title, height=alt.Step(30))


h1, h2, h3 = st.columns(3, gap="large")
with h1:
    if len(after):
        show(edge_bars(after, "prev_label", "After the previous game"))
with h2:
    if len(slots):
        show(edge_bars(slots, "session_slot", "Game number in a session"))
with h3:
    if len(dayparts):
        show(edge_bars(dayparts, "daypart", f"Time of day ({tz})"))
st.caption("A session is a run of games less than 30 minutes apart. Groups under "
           f"{MIN_GAMES} games are hidden.")
