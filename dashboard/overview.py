"""Population page: the whole Lichess sample. Reads only the dbt analytics marts (serving layer).

Served by app.py (navigation); run with: uv run chesspulse dashboard

Two kinds of interaction, on purpose:
- The filter row (speed, rating) re-queries DuckDB on the server and scopes the whole page.
- Inside a chart, Vega-Lite selections (click, shift+click, brush, legend) filter in the
  browser, instantly. That only works on small data, which is why the explorer reads
  mart_game_cube: a pre-aggregated cube of ~15k rows instead of hundreds of thousands of games.
"""

from __future__ import annotations

import os
from pathlib import Path

import altair as alt
import duckdb
import pandas as pd
import streamlit as st
from common import colorblind_toggle
from theme import (
    RESULT_LABELS,
    RESULT_ORDER,
    SPEED_ORDER,
    configure,
)

DB_PATH = Path(os.getenv("DUCKDB_PATH", Path(__file__).resolve().parents[1] / "warehouse" /
                         "chesspulse.duckdb"))  # fmt: skip
# The explorer cube is bounded (dbt warns past 50k rows), so Altair's 5k-row guard is lifted.
alt.data_transformers.disable_max_rows()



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


def pct(x: float) -> str:
    return f"{x:.1%}"


def show_chart(chart: alt.TopLevelMixin, stretch: bool = True, key: str | None = None) -> None:
    # theme=None: our own config (validated palette, both modes) instead of Streamlit's
    st.altair_chart(configure(chart, theme), theme=None, key=key,
                    width="stretch" if stretch else "content")  # fmt: skip


def stack_labels(df: pd.DataFrame, y: str, y_sort, n: str = "n") -> alt.Chart:
    """Colorblind mode: share labels centered on each segment of a 100% stacked result bar."""
    d = df.sort_values([y, "result_order"]).copy()
    total = d.groupby(y)[n].transform("sum")
    d["_share"] = d[n] / total
    d["_mid"] = d.groupby(y)["_share"].cumsum() - d["_share"] / 2
    d["_label"] = d["_share"].map(lambda v: f"{v:.0%}" if v >= 0.08 else "")
    return alt.Chart(d).mark_text(color=theme.surface, fontWeight=600, fontSize=12).encode(
        x="_mid:Q", y=alt.Y(f"{y}:N", sort=y_sort), text="_label:N"
    )


def show_table(df: pd.DataFrame, label: str = "Show data") -> None:
    with st.expander(label):
        st.dataframe(df, hide_index=True, width="stretch")


# --------------------------------------------------------------------------- header + filters
st.title("ChessPulse")
st.caption(
    f"Rated Lichess games played {meta['first_day']:%d %b %Y} – {meta['last_day']:%d %b %Y}. "
    "Source: Lichess open database (CC0). Times are UTC."
)

f1, f2, f3 = st.columns([1.4, 2, 0.8], gap="large")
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
with f3:
    theme = colorblind_toggle()

full_rating_range = (lo, hi) == (bands[0], bands[-1])
# Unrated games (NULL band) are only included when the rating filter is untouched.
WHERE = (
    f"speed in ({', '.join('?' * len(speeds))}) and "
    + ("(elo_band between ? and ? or elo_band is null)" if full_rating_range
       else "elo_band between ? and ?")
)  # fmt: skip
P = (*speeds, lo, hi)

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

# --------------------------------------------------------------------------- 1. explorer
st.subheader("Explore: every chart filters the others")
st.caption(
    "Click a speed, a result or an opening to select it (shift+click adds more). Drag across "
    "the rating chart to brush a range. Click the legend to isolate a result. "
    "Double-click a chart to clear its selection. Gray shows everything in the filter row, "
    "color shows the games that match your selections in the *other* charts."
)

cube = query(f"""
    select speed, elo_band, opening_family,
           case termination when 'Normal' then 'Mate or resignation'
                            when 'Time forfeit' then 'Time forfeit' else 'Other' end as ending,
           winner, sum(games)::bigint games, sum(white_score_sum)::double white_score_sum,
           sum(ply_count_sum)::bigint ply_count_sum
    from analytics.mart_game_cube where {WHERE}
    group by all
""", P)  # fmt: skip
cube["result"] = cube["winner"].map(RESULT_LABELS)
cube["draws"] = cube["games"].where(cube["winner"] == "draw", 0)
cube["band_end"] = cube["elo_band"] + 200
cube = cube.drop(columns="winner")

pick_speed = alt.selection_point(name="pick_speed", fields=["speed"])
brush_band = alt.selection_interval(
    name="brush_band", encodings=["x"],
    mark=alt.BrushConfig(fill=theme.series_primary, fillOpacity=0.1,
                         stroke=theme.series_primary, strokeOpacity=0.6),
)
pick_result = alt.selection_point(name="pick_result", fields=["result"], bind="legend")
pick_opening = alt.selection_point(name="pick_opening", fields=["opening_family"])
base = alt.Chart()  # every view shares the explorer's single top-level dataset

# Live summary of the games matching ALL selections (as in a linked-brushing counter).
summary = (
    base.transform_filter(pick_speed & brush_band & pick_result & pick_opening)
    .transform_aggregate(games="sum(games)", ws="sum(white_score_sum)", dr="sum(draws)",
                         plies="sum(ply_count_sum)")  # fmt: skip
    .transform_calculate(label=(
        "format(datum.games, ',') + ' games selected  ·  White scores ' "
        "+ format(datum.ws / datum.games, '.1%') + '  ·  Draws ' "
        "+ format(datum.dr / datum.games, '.1%') + '  ·  ' "
        "+ format(datum.plies / datum.games / 2, '.0f') + ' moves on average'"
    ))
    .mark_text(align="left", baseline="middle", fontSize=15, fontWeight=600, color=theme.text)
    .encode(text="label:N", x=alt.value(0), y=alt.value(12))
    .properties(width=900, height=24)
)

def matches(*names: str) -> str:
    """Vega expression: does this row pass the named selections? (an empty selection passes)"""
    return " && ".join(
        f"(!length(data('{n}_store')) || vlSelectionTest('{n}_store', datum))" for n in names
    )


def linked_bars(view: alt.Chart, key: str, others: tuple[str, ...]) -> alt.Chart:
    """Aggregate per `key`: all games (gray) and games matching the OTHER views' selections."""
    return (
        view.transform_calculate(matched=f"({matches(*others)}) ? datum.games : 0")
        .transform_aggregate(total="sum(games)", matched="sum(matched)", groupby=key)
        .transform_calculate(matched_share="datum.matched / datum.total")
    )


linked_tooltip = [
    alt.Tooltip("total:Q", title="All games", format=","),
    alt.Tooltip("matched:Q", title="Matching other selections", format=","),
    alt.Tooltip("matched_share:Q", title="Share", format=".1%"),
]
# Each linked view has three layers: gray "all games", colored "matching the other views",
# and on top an invisible full-size bar that receives clicks, brushes and hover. Without it a
# click on the colored layer would not reach a selection defined on another layer.

# Speed: click to select.
speed_data = linked_bars(base, ["speed"], ("brush_band", "pick_result", "pick_opening"))
speed_y = alt.Y("speed:N", sort=SPEED_ORDER, title=None)
speed_view = alt.layer(
    speed_data.mark_bar(color=theme.context, cornerRadiusEnd=4)
    .encode(y=speed_y, x=alt.X("total:Q", title="Games", axis=alt.Axis(format="~s"))),
    speed_data.mark_bar(cornerRadiusEnd=4)
    .encode(y=speed_y, x="matched:Q",
            color=alt.Color("speed:N", scale=theme.speed_scale(), legend=None),
            opacity=alt.condition(pick_speed, alt.value(1.0), alt.value(0.3))),
    speed_data.mark_bar(color="transparent")
    .encode(y=speed_y, x="total:Q",
            tooltip=[alt.Tooltip("speed:N", title="Speed"), *linked_tooltip])
    .add_params(pick_speed),
).properties(width=190, height=170, title="Speed")

# Rating: drag to brush a range of 200-point bands.
band_data = linked_bars(
    base.transform_filter("isValid(datum.elo_band)"), ["elo_band", "band_end"],
    ("pick_speed", "pick_result", "pick_opening"),
).transform_calculate(band=alt.expr.format(alt.datum.elo_band, "d") + "–"
                      + alt.expr.format(alt.datum.band_end - 1, "d"))  # fmt: skip
# A FIXED x domain matters here: if the domain followed the data, every click in another view
# would re-run this scale, re-trigger the brush's scale signal and crash it while no brush is
# drawn yet (an undefined brush range under Streamlit's CSP-safe Vega interpreter).
rated_bands = cube["elo_band"].dropna()
if rated_bands.empty:
    rated_bands = pd.Series([lo, hi])
band_x = alt.X("elo_band:Q", title="Average rating",
               scale=alt.Scale(domain=[int(rated_bands.min()), int(rated_bands.max()) + 200],
                               nice=False),
               axis=alt.Axis(format="d", labelAngle=0, tickMinStep=200))  # fmt: skip
band_view = alt.layer(
    band_data.mark_bar(color=theme.context, stroke=theme.surface, strokeWidth=2)
    .encode(x=band_x, x2="band_end:Q", y2=alt.datum(0),
            y=alt.Y("total:Q", title="Games", axis=alt.Axis(format="~s"))),
    band_data.mark_bar(color=theme.series_primary, stroke=theme.surface, strokeWidth=2)
    .encode(x=band_x, x2="band_end:Q", y="matched:Q", y2=alt.datum(0)),
    band_data.mark_bar(color="transparent")
    .encode(x=band_x, x2="band_end:Q", y="total:Q", y2=alt.datum(0),
            tooltip=[alt.Tooltip("band:N", title="Average rating"), *linked_tooltip])
    .add_params(brush_band),
).properties(width=330, height=170, title="Rating (drag to brush)")

# How games end, split by result. Click a segment or the legend to isolate a result.
ENDING_ORDER = ["Mate or resignation", "Time forfeit", "Other"]
result_bars = (
    base.mark_bar(stroke=theme.surface, strokeWidth=1)
    .transform_filter(pick_speed & brush_band & pick_opening)
    .transform_calculate(result_order=f"indexof({RESULT_ORDER}, datum.result)")
    .encode(
        y=alt.Y("ending:N", title=None, sort=ENDING_ORDER),
        x=alt.X("sum(games):Q", title="Games", axis=alt.Axis(format="~s")),
        color=alt.Color("result:N", scale=theme.result_scale(),
                        legend=alt.Legend(title=None, orient="top", direction="horizontal")),
        order=alt.Order("result_order:Q"),
        opacity=alt.condition(pick_result, alt.value(1.0), alt.value(0.25)),
        tooltip=[alt.Tooltip("ending:N", title="Ending"), alt.Tooltip("result:N", title="Result"),
                 alt.Tooltip("sum(games):Q", title="Games in selection", format=",")],
    )  # fmt: skip
    .add_params(pick_result)
)
result_layers = [result_bars]
if theme.colorblind:  # share of each result, written on its segment
    result_layers.append(
        base.transform_filter(pick_speed & brush_band & pick_opening)
        .transform_aggregate(games="sum(games)", groupby=["ending", "result"])
        .transform_calculate(result_order=f"indexof({RESULT_ORDER}, datum.result)")
        .transform_joinaggregate(total="sum(games)", groupby=["ending"])
        .transform_window(cum="sum(games)", groupby=["ending"], frame=[None, 0],
                          sort=[alt.SortField("result_order")])  # fmt: skip
        .transform_calculate(
            mid="datum.cum - datum.games / 2",
            label="datum.games / datum.total >= 0.1 "
            "? format(datum.games / datum.total, '.0%') : ''",
        )
        .mark_text(color=theme.surface, fontWeight=600, fontSize=12)
        .encode(x="mid:Q", y=alt.Y("ending:N", sort=ENDING_ORDER), text="label:N")
    )
result_view = alt.layer(*result_layers).properties(width=250, height=130, title="How games end")

# Top 15 openings within the other selections: share of games, and white's score.
openings = (
    base.transform_filter(pick_speed & brush_band & pick_result)
    .transform_aggregate(games="sum(games)", ws="sum(white_score_sum)", dr="sum(draws)",
                         groupby=["opening_family"])  # fmt: skip
    .transform_joinaggregate(total="sum(games)")
    .transform_calculate(share="datum.games / datum.total", white_score="datum.ws / datum.games",
                         draw_rate="datum.dr / datum.games")  # fmt: skip
    .transform_window(rank="row_number()", sort=[alt.SortField("games", order="descending")])
    .transform_filter("datum.rank <= 15")
)
opening_y = alt.Y("opening_family:N", title=None,
                  sort=alt.EncodingSortField("games", order="descending"))  # fmt: skip
opening_tooltip = [
    alt.Tooltip("opening_family:N", title="Opening"),
    alt.Tooltip("games:Q", title="Games", format=","),
    alt.Tooltip("share:Q", title="Share of selection", format=".1%"),
    alt.Tooltip("white_score:Q", title="White's score", format=".1%"),
    alt.Tooltip("draw_rate:Q", title="Draws", format=".1%"),
]
opening_bars = (
    openings.mark_bar(color=theme.series_primary, cornerRadiusEnd=4)
    .encode(y=opening_y, x=alt.X("share:Q", title="Share of selected games",
                                 axis=alt.Axis(format="%")),
            opacity=alt.condition(pick_opening, alt.value(1.0), alt.value(0.3)),
            tooltip=opening_tooltip)  # fmt: skip
    .add_params(pick_opening)
    .properties(width=360, height=330, title="Top 15 openings (click to select)")
)
opening_scores = alt.layer(
    alt.Chart(pd.DataFrame({"x": [0.5]})).mark_rule(color=theme.axis).encode(x="x:Q"),
    openings.mark_circle(size=90, color=theme.series_primary, stroke=theme.surface,
                         strokeWidth=2, opacity=1)  # fmt: skip
    .encode(y=alt.Y("opening_family:N", sort=alt.EncodingSortField("games", order="descending"),
                    axis=None),
            x=alt.X("white_score:Q", title="White's score (left of 50%: black does better)",
                    scale=alt.Scale(zero=False, padding=12), axis=alt.Axis(format="%")),
            tooltip=opening_tooltip),  # fmt: skip
).properties(width=280, height=330, title="White's score")

explorer = alt.vconcat(
    summary,
    alt.hconcat(speed_view, band_view, result_view, spacing=36).resolve_scale(color="independent"),
    alt.hconcat(opening_bars, opening_scores, spacing=12),
    spacing=28,
    data=cube,
).resolve_scale(color="independent")  # speed colors and result colors are different scales
show_chart(explorer, stretch=False, key="explorer")
show_table(
    cube.groupby(["speed", "ending", "result"], as_index=False)["games"].sum(),
    "Show data (games by speed, ending and result)",
)

st.divider()

# --------------------------------------------------------------------------- 2. ratings
left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("Does the favorite win as often as Elo predicts?")
    st.caption(
        "Score of the higher-rated player by rating gap, against the score the Elo formula "
        "expects. Wins count 1, draws ½. Hover for exact values."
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
    series = {"expected": "Elo expectation", "actual": "Actual score"}
    gap_long = gap.melt(id_vars=["rating_gap"], value_vars=list(series), var_name="series",
                        value_name="score").replace({"series": series})  # fmt: skip

    gap_x = alt.X("rating_gap:Q", title="Rating gap (points)", scale=alt.Scale(domain=[0, 700]))
    gap_color = alt.Color("series:N", scale=alt.Scale(domain=list(series.values()),
                          range=[theme.reference, theme.series_primary]),
                          legend=alt.Legend(title=None))  # fmt: skip
    hover = alt.selection_point(name="gap_hover", fields=["rating_gap"], nearest=True,
                                on="pointerover", clear="pointerout", empty=False)  # fmt: skip
    line = alt.Chart(gap_long).encode(
        x=gap_x,
        y=alt.Y("score:Q", title="Favorite's score", scale=alt.Scale(zero=False),
                axis=alt.Axis(format="%")),
        color=gap_color,
    )  # fmt: skip
    last = gap_long[gap_long["rating_gap"] == gap_long["rating_gap"].max()]
    # The reference (Elo expectation) is always dashed; colorblind mode also varies the marker.
    gap_dash = alt.StrokeDash("series:N", legend=None, scale=alt.Scale(
        domain=list(series.values()), range=[[5, 4], [1, 0]]))  # fmt: skip
    gap_shape = (alt.Shape("series:N", legend=None, scale=alt.Scale(
        domain=list(series.values()), range=["square", "circle"]))
        if theme.colorblind else alt.value("circle"))  # fmt: skip
    gap_chart = alt.layer(
        line.mark_line(strokeWidth=2).encode(strokeDash=gap_dash),
        line.mark_point(size=64, filled=True, opacity=1, stroke=theme.surface, strokeWidth=2)
        .encode(shape=gap_shape),
        # crosshair: one tooltip with every series at the hovered gap
        alt.Chart(gap).mark_rule(color=theme.axis, strokeWidth=1).encode(
            x="rating_gap:Q",
            opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=[alt.Tooltip("gap_label:N", title="Rating gap"),
                     alt.Tooltip("expected:Q", title="Elo expectation", format=".1%"),
                     alt.Tooltip("actual:Q", title="Actual score", format=".1%"),
                     alt.Tooltip("upset_rate:Q", title="Upsets", format=".1%"),
                     alt.Tooltip("games:Q", title="Games", format=",")],
        ).add_params(hover),  # fmt: skip
        # selective direct labels: the last point of each line names its series
        alt.Chart(last).mark_text(align="left", dx=10, color=theme.text_secondary)
        .encode(x="rating_gap:Q", y="score:Q", text="series:N"),
    ).properties(height=360)
    show_chart(gap_chart)
    show_table(gap[["gap_label", "games", "expected", "actual", "upset_rate"]])

with right:
    st.subheader("White's edge by rating")
    st.caption("Results per average-rating band. Click the legend to isolate one result.")
    res = query(f"""
        select elo_band, sum(games) games, sum(white_wins) white, sum(draws) draw,
               sum(black_wins) black
        from analytics.mart_results_by_elo_band
        where {WHERE} and elo_band is not null
        group by elo_band having sum(games) >= 30 order by elo_band
    """, P)  # fmt: skip
    res["band"] = res["elo_band"].map(band_label)
    res_long = res.melt(id_vars=["band", "elo_band"], value_vars=list(RESULT_LABELS),
                        var_name="winner", value_name="n")  # fmt: skip
    res_long["result"] = res_long["winner"].map(RESULT_LABELS)
    res_long["share"] = res_long["n"] / res_long.groupby("band")["n"].transform("sum")
    res_long["result_order"] = res_long["result"].map(RESULT_ORDER.index)
    isolate = alt.selection_point(name="isolate_result", fields=["result"], bind="legend")
    edge = (
        alt.Chart(res_long)
        .mark_bar(stroke=theme.surface, strokeWidth=2)
        .encode(
            y=alt.Y("band:N", title="Average rating", sort=res["band"].tolist()),
            x=alt.X("share:Q", title=None, stack="normalize", axis=alt.Axis(format="%")),
            color=alt.Color("result:N", scale=theme.result_scale(), legend=alt.Legend(title=None)),
            order=alt.Order("result_order:Q"),
            opacity=alt.condition(isolate, alt.value(1.0), alt.value(0.2)),
            tooltip=[alt.Tooltip("band:N", title="Average rating"),
                     alt.Tooltip("result:N", title="Result"),
                     alt.Tooltip("share:Q", title="Share", format=".1%"),
                     alt.Tooltip("n:Q", title="Games", format=",")],
        )  # fmt: skip
        .add_params(isolate)
    )
    if theme.colorblind:
        edge = alt.layer(edge, stack_labels(res_long, "band", res["band"].tolist()))
    show_chart(edge.properties(height=360))
    show_table(res[["band", "games", "white", "draw", "black"]])

st.divider()

# --------------------------------------------------------------------------- 3. openings
st.subheader("Openings")
st.caption(
    "All opening families under the current filters. Sort by any column, search with the "
    "magnifier, and select a row to see that opening in detail below."
)
op_band = query(f"""
    select opening_family, elo_band, sum(games) games, sum(white_score_sum)::double ws,
           sum(draws) draws, sum(ply_count_sum)::bigint plies
    from analytics.mart_opening_performance where {WHERE}
    group by all
""", P)  # fmt: skip
op = op_band.groupby("opening_family", as_index=False)[["games", "ws", "draws", "plies"]].sum()
op["share"] = op["games"] / op["games"].sum() * 100
op["white_score"] = op["ws"] / op["games"] * 100
op["draw_rate"] = op["draws"] / op["games"] * 100
op["avg_moves"] = op["plies"] / op["games"] / 2
shown_bands = [b for b in bands if lo <= b <= hi]
profile = (op_band.dropna(subset=["elo_band"])
           .pivot_table(index="opening_family", columns="elo_band", values="games", aggfunc="sum")
           .reindex(columns=shown_bands).fillna(0))  # fmt: skip
op["rating_profile"] = op["opening_family"].map(lambda f: profile.loc[f].tolist()
                                                if f in profile.index else [])  # fmt: skip
op = op.sort_values("games", ascending=False).reset_index(drop=True)

table = st.dataframe(
    op[["opening_family", "games", "share", "white_score", "draw_rate", "avg_moves",
        "rating_profile"]],
    hide_index=True,
    width="stretch",
    height=390,
    on_select="rerun",
    selection_mode="single-row",
    selection_default={"selection": {"rows": [0]}},
    key="opening_table",
    column_config={
        "opening_family": st.column_config.TextColumn("Opening family", pinned=True),
        "games": st.column_config.NumberColumn("Games", format="localized"),
        "share": st.column_config.ProgressColumn(
            "Share of games", format="%.1f%%", min_value=0, max_value=float(op["share"].max())),
        "white_score": st.column_config.ProgressColumn(
            "White's score", format="%.1f%%", min_value=0, max_value=100,
            help="Wins count 1, draws ½, from white's point of view."),
        "draw_rate": st.column_config.NumberColumn("Draws", format="%.1f%%"),
        "avg_moves": st.column_config.NumberColumn("Avg. moves", format="%.0f"),
        "rating_profile": st.column_config.BarChartColumn(
            f"Games by rating ({lo}→{hi + 199})", y_min=0,
            color=theme.series_primary),
    },  # fmt: skip
)
rows = table.selection.rows if table is not None else []
family = op.loc[rows[0] if rows else 0, "opening_family"]

st.markdown(f"#### {family}")
cmp = query(f"""
    select elo_band,
           sum(games) filter (where opening_family = ?) as pick_games,
           sum(white_score_sum::double) filter (where opening_family = ?)
               / sum(games) filter (where opening_family = ?) as pick,
           sum(white_score_sum)::double / sum(games) as all_openings
    from analytics.mart_opening_performance
    where {WHERE} and elo_band is not null
    group by elo_band
    having sum(games) filter (where opening_family = ?) >= 30
    order by elo_band
""", (family, family, family, *P, family))  # fmt: skip
by_speed = query(f"""
    select speed, sum(white_wins) white, sum(draws) draw, sum(black_wins) black, sum(games) games
    from analytics.mart_opening_performance where {WHERE} and opening_family = ?
    group by speed
""", (*P, family))  # fmt: skip

d1, d2 = st.columns([3, 2], gap="large")
with d1:
    st.caption(f"White's score by rating: {family} against all openings "
               "(bands with at least 30 games of this opening).")  # fmt: skip
    if cmp.empty:
        st.info("Not enough games of this opening in any rating band.")
    else:
        cmp["band"] = cmp["elo_band"].astype(int).map(band_label)
        # fixed field names; the opening's name (may contain quotes) is only ever a label
        cmp_long = cmp.melt(id_vars=["elo_band", "band", "pick_games"],
                            value_vars=["pick", "all_openings"], var_name="series",
                            value_name="white_score")  # fmt: skip
        cmp_long["series"] = cmp_long["series"].map({"pick": family,
                                                     "all_openings": "All openings"})
        cmp_hover = alt.selection_point(name="cmp_hover", fields=["elo_band"], nearest=True,
                                        on="pointerover", clear="pointerout", empty=False)
        enc = alt.Chart(cmp_long).encode(
            x=alt.X("elo_band:Q", title="Average rating", axis=alt.Axis(format="d")),
            y=alt.Y("white_score:Q", title="White's score", scale=alt.Scale(zero=False),
                    axis=alt.Axis(format="%")),
            color=alt.Color("series:N", legend=alt.Legend(title=None), scale=alt.Scale(
                domain=[family, "All openings"], range=[theme.series_primary, theme.reference])),
        )  # fmt: skip
        cmp_domain = [family, "All openings"]
        cmp_shape = (alt.Shape("series:N", legend=None, scale=alt.Scale(
            domain=cmp_domain, range=["circle", "square"]))
            if theme.colorblind else alt.value("circle"))  # fmt: skip
        show_chart(alt.layer(
            alt.Chart(pd.DataFrame({"y": [0.5]})).mark_rule(color=theme.axis, strokeDash=[4, 4])
            .encode(y="y:Q"),
            enc.mark_line(strokeWidth=2).encode(strokeDash=alt.StrokeDash(
                "series:N", legend=None,
                scale=alt.Scale(domain=cmp_domain, range=[[1, 0], [5, 4]]))),
            enc.mark_point(size=64, filled=True, opacity=1, stroke=theme.surface, strokeWidth=2)
            .encode(shape=cmp_shape),
            alt.Chart(cmp).mark_rule(color=theme.axis).encode(
                x="elo_band:Q",
                opacity=alt.condition(cmp_hover, alt.value(1), alt.value(0)),
                tooltip=[alt.Tooltip("band:N", title="Average rating"),
                         alt.Tooltip("pick:Q", title=family, format=".1%"),
                         alt.Tooltip("all_openings:Q", title="All openings", format=".1%"),
                         alt.Tooltip("pick_games:Q", title="Games of this opening",
                                     format=",")],
            ).add_params(cmp_hover),
        ).properties(height=300))  # fmt: skip
with d2:
    st.caption(f"Results of {family} by speed.")
    sp = by_speed.melt(id_vars=["speed", "games"], value_vars=list(RESULT_LABELS),
                       var_name="winner", value_name="n")  # fmt: skip
    sp["result"] = sp["winner"].map(RESULT_LABELS)
    sp["result_order"] = sp["result"].map(RESULT_ORDER.index)
    by_speed_bars = (
        alt.Chart(sp).mark_bar(stroke=theme.surface, strokeWidth=2).encode(
            y=alt.Y("speed:N", sort=SPEED_ORDER, title=None),
            x=alt.X("n:Q", stack="normalize", title=None, axis=alt.Axis(format="%")),
            color=alt.Color("result:N", scale=theme.result_scale(), legend=alt.Legend(title=None)),
            order=alt.Order("result_order:Q"),
            tooltip=[alt.Tooltip("speed:N", title="Speed"), alt.Tooltip("result:N", title="Result"),
                     alt.Tooltip("n:Q", title="Games", format=","),
                     alt.Tooltip("games:Q", title="All games at this speed", format=",")],
        )  # fmt: skip
    )
    if theme.colorblind:
        sp_order = [s for s in SPEED_ORDER if s in set(sp["speed"])]
        by_speed_bars = alt.layer(by_speed_bars, stack_labels(sp, "speed", sp_order))
    show_chart(by_speed_bars.properties(height=300))

st.divider()

# --------------------------------------------------------------------------- 4. activity
left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("Games per day")
    st.caption(
        "Drag across the small chart to zoom the big one; hover for every speed on that day. "
        "Lichess cuts its monthly files on French time, so partly covered days at the "
        "edge of the loaded months are left out."
    )
    daily = query(f"""
        select date_day, speed, sum(games) games
        from analytics.mart_daily_activity where {WHERE} and is_complete_day
        group by all order by date_day
    """, P)  # fmt: skip
    present = [s for s in SPEED_ORDER if s in set(daily["speed"])]
    zoom = alt.selection_interval(name="zoom", encodings=["x"])
    day_hover = alt.selection_point(name="day_hover", fields=["date_day"], nearest=True,
                                    on="pointerover", clear="pointerout", empty=False)
    lines = alt.Chart(daily).mark_line(strokeWidth=2).encode(
        x=alt.X("date_day:T", title=None, scale=alt.Scale(domain=zoom)),
        y=alt.Y("games:Q", title="Games"),
        color=alt.Color("speed:N", scale=theme.speed_scale(), sort=present,
                        legend=alt.Legend(title=None, values=present)),
        strokeDash=theme.speed_dash(present),
    )  # fmt: skip
    crosshair = (
        alt.Chart(daily)
        .transform_pivot("speed", value="games", groupby=["date_day"])
        .mark_rule(color=theme.axis)
        .encode(
            x=alt.X("date_day:T", scale=alt.Scale(domain=zoom)),
            opacity=alt.condition(day_hover, alt.value(1), alt.value(0)),
            tooltip=[alt.Tooltip("date_day:T", title="Day", format="%a %d %b %Y")]
            + [alt.Tooltip(f"{s}:Q", format=",") for s in present],
        )
        .add_params(day_hover)
    )
    overview = (
        alt.Chart(daily).mark_area(color=theme.context, line={"color": theme.axis})
        .encode(x=alt.X("date_day:T", title=None), y=alt.Y("sum(games):Q", title=None,
                                                          axis=alt.Axis(labels=False, ticks=False)))
        .add_params(zoom)
        .properties(height=50)
    )  # fmt: skip
    show_chart(alt.vconcat(
        alt.layer(lines, crosshair).properties(height=290), overview, spacing=8
    ))  # fmt: skip
    show_table(daily.pivot_table(index="date_day", columns="speed", values="games",
                                 fill_value=0).reset_index())  # fmt: skip

with right:
    st.subheader("When people play")
    st.caption("Games by weekday and hour (UTC). Hover a cell for the count.")
    heat = query(f"""
        select iso_day_of_week, any_value(day_name) day_name, hour_utc, sum(games) games
        from analytics.mart_activity_heatmap where {WHERE}
        group by iso_day_of_week, hour_utc
    """, P)  # fmt: skip
    heat["day"] = heat["day_name"].str[:3]
    day_order = heat.sort_values("iso_day_of_week")["day"].unique().tolist()
    show_chart(
        alt.Chart(heat).mark_rect(stroke=theme.surface, strokeWidth=2, cornerRadius=2).encode(
            x=alt.X("hour_utc:O", title="Hour (UTC)", axis=alt.Axis(labelAngle=0,
                    values=list(range(0, 24, 3)))),
            y=alt.Y("day:N", sort=day_order, title=None),
            color=alt.Color("games:Q", scale=alt.Scale(range=theme.sequential),
                            legend=alt.Legend(title="Games", orient="right", format="~s")),
            tooltip=[alt.Tooltip("day_name:N", title="Day"),
                     alt.Tooltip("hour_utc:O", title="Hour (UTC)"),
                     alt.Tooltip("games:Q", title="Games", format=",")],
        ).properties(height=320)  # fmt: skip
    )
    grid = heat.pivot_table(index=["iso_day_of_week", "day_name"], columns="hour_utc",
                            values="games", fill_value=0).reset_index()  # fmt: skip
    grid = grid.drop(columns="iso_day_of_week")
    grid.columns = [str(c) for c in grid.columns]
    show_table(grid)
