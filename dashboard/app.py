"""ChessPulse dashboard. Reads only the dbt analytics marts (the serving layer).

Run:  uv run chesspulse dashboard     (or: uv run streamlit run dashboard/app.py)
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from theme import DARK, LIGHT, SPEED_ORDER, style

DB_PATH = Path(os.getenv("DUCKDB_PATH", Path(__file__).resolve().parents[1] / "warehouse" /
                         "chesspulse.duckdb"))  # fmt: skip
PLOTLY_CONFIG = {"displayModeBar": False}

st.set_page_config(page_title="ChessPulse", page_icon="♟", layout="wide")
theme = DARK if getattr(st.context.theme, "type", "light") == "dark" else LIGHT


# --------------------------------------------------------------------------- data access
@st.cache_data(ttl=600, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    # read_only: the dashboard must never block or corrupt a running dbt build
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        return con.execute(sql, list(params)).df()


if not DB_PATH.exists():
    st.error(f"Warehouse not found at `{DB_PATH}`. Run `uv run chesspulse run 2013-01` first.")
    st.stop()

meta = query("""
    select min(date_day) as first_day, max(date_day) as last_day,
           list(distinct speed) as speeds
    from analytics.mart_daily_activity
""").iloc[0]
bands = query(
    "select distinct elo_band from analytics.mart_results_by_elo_band "
    "where elo_band is not null order by 1"
)["elo_band"].tolist()
speeds_available = [s for s in SPEED_ORDER if s in set(meta["speeds"])]


def band_label(band: int) -> str:
    return f"{band}–{band + 199}"


# --------------------------------------------------------------------------- header + filters
st.title("ChessPulse")
st.caption(
    f"Rated Lichess games played {meta['first_day']:%d %b %Y} – {meta['last_day']:%d %b %Y}. "
    "Source: Lichess open database (CC0). Times are UTC."
)

f1, f2 = st.columns([1, 2])
with f1:
    speeds = st.pills(
        "Speed", speeds_available, selection_mode="multi", default=speeds_available
    ) or speeds_available
with f2:
    lo, hi = st.select_slider(
        "Average rating of the two players",
        options=bands,
        value=(bands[0], bands[-1]),
        format_func=band_label,
    )

full_rating_range = (lo, hi) == (bands[0], bands[-1])
# Unrated games (NULL band) are only included when the rating filter is untouched.
WHERE = (
    f"speed in ({', '.join('?' * len(speeds))}) and "
    + ("(elo_band between ? and ? or elo_band is null)" if full_rating_range
       else "elo_band between ? and ?")
)  # fmt: skip
P = (*speeds, lo, hi)


def pct(x: float) -> str:
    return f"{x:.1%}"


def show_table(df: pd.DataFrame, label: str = "Show data") -> None:
    with st.expander(label):
        st.dataframe(df, hide_index=True, width="stretch")


# --------------------------------------------------------------------------- KPI tiles
kpi = query(f"""
    select sum(games) games, sum(white_wins) white_wins, sum(draws) draws,
           sum(black_wins) black_wins, sum(ply_count_sum) plies
    from analytics.mart_results_by_elo_band where {WHERE}
""", P).iloc[0]  # fmt: skip
endings = query(f"""
    select sum(games) filter (where termination = 'Time forfeit') / sum(games) as time_share
    from analytics.mart_game_endings where {WHERE}
""", P).iloc[0]  # fmt: skip

if not kpi["games"]:
    st.info("No games match these filters.")
    st.stop()

games = int(kpi["games"])
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Games", f"{games:,}")
k2.metric("White's score", pct((kpi["white_wins"] + 0.5 * kpi["draws"]) / games),
          help="Wins count 1, draws ½. 50% would mean no first-move advantage.")
k3.metric("Draw rate", pct(kpi["draws"] / games))
k4.metric("Decided on time", pct(endings["time_share"]),
          help="Share of games that ended because a player's clock ran out.")
k5.metric("Average length", f"{kpi['plies'] / games / 2:.0f} moves")

st.divider()

# --------------------------------------------------------------------------- 1. rating gap
st.subheader("Does the favorite win as often as Elo predicts?")
st.caption(
    "Score of the higher-rated player by rating gap, against the score the Elo formula "
    "expects. Wins count 1, draws ½."
)
gap = query(f"""
    select rating_gap, sum(games) games,
           sum(expected_score_sum) / sum(games) expected,
           sum(actual_score_sum) / sum(games) actual,
           sum(upsets) / sum(games) upset_rate
    from analytics.mart_rating_gap_outcomes where {WHERE}
    group by rating_gap having sum(games) >= 30 order by rating_gap
""", P)  # fmt: skip
gap["gap_label"] = gap["rating_gap"].map(lambda g: "600+" if g == 600 else f"{g}–{g + 49}")

fig = go.Figure()
for col, name, color in [("expected", "Elo expectation", theme.reference),
                         ("actual", "Actual score", theme.series_primary)]:
    fig.add_trace(go.Scatter(
        x=gap["rating_gap"], y=gap[col], name=name, mode="lines+markers",
        line=dict(color=color, width=2), marker=dict(size=8, line=dict(width=2,
                                                                       color=theme.surface)),
        customdata=gap[["gap_label", "games", "upset_rate"]],
        hovertemplate="Gap %{customdata[0]}<br>" + name + ": %{y:.1%}<br>"
                      "Upsets: %{customdata[2]:.1%}<br>%{customdata[1]:,} games<extra></extra>",
    ))  # fmt: skip
    # selective direct label: the last point of each line names the series
    fig.add_annotation(x=gap["rating_gap"].iloc[-1], y=gap[col].iloc[-1], text=name,
                       xanchor="left", xshift=10, showarrow=False,
                       font=dict(color=theme.text_secondary))  # fmt: skip
style(fig, theme, height=380)
fig.update_xaxes(title_text="Rating gap (points)", range=[-15, 690])
fig.update_yaxes(title_text="Favorite's score", tickformat=".0%")
fig.update_layout(hovermode="x unified")
st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
show_table(gap[["gap_label", "games", "expected", "actual", "upset_rate"]])

st.divider()

# --------------------------------------------------------------------------- 2. by rating band
left, right = st.columns(2)
with left:
    st.subheader("White's edge by rating")
    st.caption("Share of white wins, draws and black wins per average-rating band.")
    res = query(f"""
        select elo_band, sum(games) games, sum(white_wins) / sum(games) white,
               sum(draws) / sum(games) draw, sum(black_wins) / sum(games) black
        from analytics.mart_results_by_elo_band
        where {WHERE} and elo_band is not null
        group by elo_band having sum(games) >= 30 order by elo_band
    """, P)  # fmt: skip
    res["band"] = res["elo_band"].map(band_label)
    fig = go.Figure()
    for col, name, color in [("white", "White wins", theme.white_win),
                             ("draw", "Draw", theme.draw),
                             ("black", "Black wins", theme.black_win)]:
        fig.add_trace(go.Bar(
            y=res["band"], x=res[col], name=name, orientation="h",
            marker=dict(color=color, line=dict(color=theme.surface, width=1)),
            customdata=res["games"],
            hovertemplate="%{y}<br>" + name + ": %{x:.1%}<br>%{customdata:,} games<extra></extra>",
        ))  # fmt: skip
    style(fig, theme, height=380)
    fig.update_layout(barmode="stack", bargap=0.45)
    fig.update_xaxes(tickformat=".0%", range=[0, 1])
    fig.update_yaxes(title_text="Average rating", autorange="reversed")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    show_table(res[["band", "games", "white", "draw", "black"]])

with right:
    st.subheader("How games end")
    st.caption("Checkmate or resignation versus running out of time, per speed.")
    end = query(f"""
        select speed,
               case when termination in ('Normal', 'Time forfeit') then termination
                    else 'Other' end as ending,
               sum(games) games
        from analytics.mart_game_endings where {WHERE}
        group by all
    """, P)  # fmt: skip
    end["share"] = end["games"] / end.groupby("speed")["games"].transform("sum")
    end["ending"] = end["ending"].replace({"Normal": "Mate or resignation"})
    order = [s for s in SPEED_ORDER if s in set(end["speed"])]
    fig = go.Figure()
    for ending, color in [("Mate or resignation", theme.speed_colors["bullet"]),
                          ("Time forfeit", theme.speed_colors["blitz"]),
                          ("Other", theme.reference)]:
        d = (end[end["ending"] == ending].set_index("speed")[["games", "share"]]
             .reindex(order).fillna(0))  # fmt: skip
        if not d["games"].any():
            continue
        fig.add_trace(go.Bar(
            y=order, x=d["share"], name=ending, orientation="h",
            marker=dict(color=color, line=dict(color=theme.surface, width=1)),
            customdata=d["games"],
            hovertemplate="%{y}<br>" + ending + ": %{x:.1%}<br>%{customdata:,.0f} games"
                          "<extra></extra>",
        ))  # fmt: skip
    style(fig, theme, height=380)
    fig.update_layout(barmode="stack", bargap=0.5)
    fig.update_xaxes(tickformat=".0%", range=[0, 1])
    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    show_table(end.pivot_table(index="speed", columns="ending", values="games", fill_value=0)
               .reset_index())  # fmt: skip

st.divider()

# --------------------------------------------------------------------------- 3. openings
st.subheader("Openings")
op = query(f"""
    select opening_family, sum(games) games, sum(white_score_sum) / sum(games) white_score,
           sum(draws) / sum(games) draw_rate
    from analytics.mart_opening_performance where {WHERE}
    group by opening_family order by games desc
""", P)  # fmt: skip
op["share"] = op["games"] / op["games"].sum()
top = op.head(15)

left, right = st.columns(2)
with left:
    st.caption("Most played opening families (share of games).")
    fig = go.Figure(go.Bar(
        y=top["opening_family"], x=top["share"], orientation="h",
        marker=dict(color=theme.series_primary, cornerradius=4),
        text=top["share"].map(pct), textposition="outside",
        textfont=dict(color=theme.text_secondary),
        customdata=top["games"],
        hovertemplate="%{y}<br>%{x:.1%} of games<br>%{customdata:,} games<extra></extra>",
    ))  # fmt: skip
    style(fig, theme, height=460)
    fig.update_xaxes(tickformat=".0%", range=[0, top["share"].max() * 1.2])
    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)

with right:
    st.caption("White's score with the same openings. Left of 50%: black does better.")
    fig = go.Figure(go.Scatter(
        y=top["opening_family"], x=top["white_score"], mode="markers",
        marker=dict(size=11, color=theme.series_primary,
                    line=dict(width=2, color=theme.surface)),
        customdata=top[["games", "draw_rate"]],
        hovertemplate="%{y}<br>White's score: %{x:.1%}<br>Draws: %{customdata[1]:.1%}"
                      "<br>%{customdata[0]:,} games<extra></extra>",
    ))  # fmt: skip
    fig.add_vline(x=0.5, line=dict(color=theme.axis, width=1))
    style(fig, theme, height=460)
    spread = max(abs(top["white_score"] - 0.5).max(), 0.05) + 0.03
    fig.update_xaxes(tickformat=".0%", range=[0.5 - spread, 0.5 + spread])
    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)

show_table(op, "Show all opening families")

st.divider()

# --------------------------------------------------------------------------- 4. activity
left, right = st.columns([3, 2])
with left:
    st.subheader("Games per day")
    st.caption(
        "Lichess cuts its monthly files on French time, so days at the edge of the loaded "
        "months are only partly covered. Those days are left out here."
    )
    daily = query(f"""
        select date_day, speed, sum(games) games
        from analytics.mart_daily_activity where {WHERE} and is_complete_day
        group by all order by date_day
    """, P)  # fmt: skip
    fig = go.Figure()
    for speed in [s for s in SPEED_ORDER if s in set(daily["speed"])]:
        d = daily[daily["speed"] == speed]
        fig.add_trace(go.Scatter(
            x=d["date_day"], y=d["games"], name=speed, mode="lines",
            line=dict(color=theme.speed_colors[speed], width=2),
            hovertemplate=speed + ": %{y:,}<extra></extra>",
        ))  # fmt: skip
    style(fig, theme, height=360)
    fig.update_layout(hovermode="x unified")
    fig.update_yaxes(title_text="Games", rangemode="tozero")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    show_table(daily.pivot_table(index="date_day", columns="speed", values="games",
                                 fill_value=0).reset_index())  # fmt: skip

with right:
    st.subheader("When people play")
    heat = query(f"""
        select iso_day_of_week, any_value(day_name) day_name, hour_utc, sum(games) games
        from analytics.mart_activity_heatmap where {WHERE}
        group by iso_day_of_week, hour_utc
    """, P)  # fmt: skip
    grid = (heat.pivot_table(index=["iso_day_of_week", "day_name"], columns="hour_utc",
                             values="games", fill_value=0)
            .reindex(columns=range(24), fill_value=0).sort_index())  # fmt: skip
    days = [name[:3] for _, name in grid.index]
    n = len(theme.sequential) - 1
    fig = go.Figure(go.Heatmap(
        z=grid.values, x=list(range(24)), y=days, xgap=2, ygap=2,
        colorscale=[[i / n, c] for i, c in enumerate(theme.sequential)],
        colorbar=dict(title=dict(text="Games", font=dict(color=theme.text_secondary)),
                      tickfont=dict(color=theme.text_secondary), thickness=10,
                      outlinewidth=0),
        hovertemplate="%{y} %{x}:00 UTC<br>%{z:,} games<extra></extra>",
    ))  # fmt: skip
    style(fig, theme, height=360)
    fig.update_xaxes(title_text="Hour (UTC)", dtick=3, showgrid=False)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    table = grid.reset_index().drop(columns="iso_day_of_week")
    table.columns = [str(c) for c in table.columns]
    show_table(table)
