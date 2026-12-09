"""Chart palette and Altair (Vega-Lite) styling, in light and dark variants.

Colors are validated for color-vision deficiency (CVD) in both modes. Rules:
- categorical colors follow the ENTITY (speed "blitz" is always the same color), never its rank;
- sequential magnitude uses one hue, light -> dark;
- white-vs-black outcomes are diverging: blue <-> red with a neutral gray "draw" in the middle.

Colorblind mode (DARK_CB) goes further than the default palette, which already passes the CVD
checks: it switches to Okabe-Ito-based hues (blue <-> orange outcomes, the safest pair for red-green
CVD) and turns on secondary encodings (dash patterns, marker shapes, value labels), so no chart
relies on color alone. Its hues were refitted into the dark-mode lightness band and validated
on all pairs; Okabe-Ito's yellow could not stay (dimmed, it collapses into orange for deutans),
so "classical" uses Paul Tol's wine instead.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import altair as alt

SPEED_ORDER = ["ultrabullet", "bullet", "blitz", "rapid", "classical", "correspondence"]
RESULT_LABELS = {"white": "White wins", "draw": "Draw", "black": "Black wins"}
RESULT_ORDER = list(RESULT_LABELS.values())
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'
# Secondary encodings for colorblind mode: every speed also has its own dash pattern.
SPEED_DASH = {
    "ultrabullet": [2, 2], "bullet": [1, 0], "blitz": [7, 3], "rapid": [1, 3],
    "classical": [10, 3, 2, 3], "correspondence": [4, 4],
}  # fmt: skip


@dataclass(frozen=True)
class Theme:
    mode: str
    surface: str
    text: str
    text_secondary: str
    grid: str
    axis: str
    context: str  # unselected / "everything" layer behind a selection
    speed_colors: dict[str, str]
    series_primary: str
    reference: str
    white_win: str
    draw: str
    black_win: str
    sequential: list[str]
    colorblind: bool = False  # secondary encodings on: dashes, shapes, value labels

    def speed_scale(self) -> alt.Scale:
        return alt.Scale(domain=SPEED_ORDER, range=[self.speed_colors[s] for s in SPEED_ORDER])

    def result_scale(self) -> alt.Scale:
        return alt.Scale(domain=RESULT_ORDER, range=[self.white_win, self.draw, self.black_win])

    def speed_dash(self, values: list[str]):
        """Dash pattern per speed in colorblind mode, solid lines otherwise. The legend uses the
        same field and title as the color legend, so Vega-Lite merges them into one legend whose
        symbols show both the color and the dash."""
        if not self.colorblind:
            return alt.value([1, 0])
        dashes = alt.Scale(domain=SPEED_ORDER, range=[SPEED_DASH[x] for x in SPEED_ORDER])
        return alt.StrokeDash("speed:N", legend=alt.Legend(title=None, values=values), scale=dashes)


LIGHT = Theme(
    mode="light",
    surface="#ffffff",
    text="#191919",
    text_secondary="#666666",
    grid="#e7e7e7",
    axis="#c2c2c2",
    context="#e3e3e3",
    speed_colors={
        "bullet": "#257de0", "blitz": "#f47230", "rapid": "#00b894",
        "classical": "#f2a600", "ultrabullet": "#ee7fac", "correspondence": "#008a17",
    },  # fmt: skip
    series_primary="#257de0",
    reference="#999999",
    white_win="#257de0",
    draw="#c2c2c2",
    black_win="#ec4647",
    sequential=["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"],
)

DARK = Theme(
    mode="dark",
    surface="#191919",
    text="#efefef",
    text_secondary="#9c9c9c",
    grid="#303030",
    axis="#474747",
    context="#353535",
    speed_colors={
        "bullet": "#338ced", "blitz": "#e76624", "rapid": "#00a888",
        "classical": "#d28e05", "ultrabullet": "#e24d8b", "correspondence": "#0aac23",
    },  # fmt: skip
    series_primary="#338ced",
    reference="#7a7a7a",
    white_win="#338ced",
    draw="#5a5a5a",
    black_win="#eb6263",
    # dark mode: low values recede toward the dark surface, high values are bright
    sequential=["#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"],
)


def configure(chart: alt.TopLevelMixin, theme: Theme) -> alt.TopLevelMixin:
    """Thin, quiet chrome: hairline grid, no view border, system sans, secondary-ink labels."""
    quiet = dict(labelColor=theme.text_secondary, titleColor=theme.text_secondary,
                 titleFontWeight="normal", labelFontSize=12, titleFontSize=12)  # fmt: skip
    return (
        chart.configure(background=theme.surface, font=FONT, padding=8)
        .configure_view(stroke=None)
        .configure_axis(gridColor=theme.grid, domainColor=theme.axis, tickColor=theme.axis,
                        labelLimit=200, **quiet)  # fmt: skip
        .configure_legend(orient="top", **quiet)
        .configure_header(labelColor=theme.text_secondary, titleColor=theme.text_secondary)
        .configure_title(color=theme.text, subtitleColor=theme.text_secondary, anchor="start",
                         fontSize=14, fontWeight=600, subtitleFontSize=12, offset=8)  # fmt: skip
    )


# Colorblind mode, dark. Validated (dataviz validate_palette.js, dark, surface #191919, all pairs):
# lightness band, chroma floor, contrast PASS; worst CVD pair rapid/ultrabullet dE 7.6 (deutan),
# legal only with secondary encoding, which this mode always adds.
DARK_CB = replace(
    DARK,
    colorblind=True,
    speed_colors={
        "bullet": "#47a6da", "blitz": "#cd8d03", "rapid": "#009e73",
        "classical": "#9e3868", "ultrabullet": "#cc79a7", "correspondence": "#0072b2",
    },  # fmt: skip
    series_primary="#47a6da",
    white_win="#47a6da",
    black_win="#cd8d03",
)
LIGHT_CB = replace(LIGHT, colorblind=True)  # light palette passes CVD; adds secondary encodings
