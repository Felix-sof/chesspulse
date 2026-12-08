"""Chart palette and Altair (Vega-Lite) styling, in light and dark variants.

Colors are validated for color-vision deficiency (CVD) in both modes. Rules:
- categorical colors follow the ENTITY (speed "blitz" is always the same color), never its rank;
- sequential magnitude uses one hue, light -> dark;
- white-vs-black outcomes are diverging: blue <-> red with a neutral gray "draw" in the middle.
"""

from __future__ import annotations

from dataclasses import dataclass

import altair as alt

SPEED_ORDER = ["ultrabullet", "bullet", "blitz", "rapid", "classical", "correspondence"]
RESULT_LABELS = {"white": "White wins", "draw": "Draw", "black": "Black wins"}
RESULT_ORDER = list(RESULT_LABELS.values())
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'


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

    def speed_scale(self) -> alt.Scale:
        return alt.Scale(domain=SPEED_ORDER, range=[self.speed_colors[s] for s in SPEED_ORDER])

    def result_scale(self) -> alt.Scale:
        return alt.Scale(domain=RESULT_ORDER, range=[self.white_win, self.draw, self.black_win])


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
