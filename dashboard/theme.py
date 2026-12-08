"""Chart palette and Plotly styling, in light and dark variants.

Colors are validated for color-vision deficiency (CVD) in both modes. Rules:
- categorical colors follow the ENTITY (speed "blitz" is always the same color), never its rank;
- sequential magnitude uses one hue, light -> dark;
- white-vs-black outcomes are diverging: blue <-> red with a neutral gray "draw" in the middle.
"""

from __future__ import annotations

from dataclasses import dataclass

SPEED_ORDER = ["ultrabullet", "bullet", "blitz", "rapid", "classical", "correspondence"]


@dataclass(frozen=True)
class Theme:
    mode: str
    surface: str
    text: str
    text_secondary: str
    grid: str
    axis: str
    speed_colors: dict[str, str]
    series_primary: str
    reference: str
    white_win: str
    draw: str
    black_win: str
    sequential: list[str]


LIGHT = Theme(
    mode="light",
    surface="#ffffff",
    text="#191919",
    text_secondary="#666666",
    grid="#e7e7e7",
    axis="#c2c2c2",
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


def style(fig, theme: Theme, height: int = 360):
    """Thin, quiet chrome: hairline grid, no chart border, system sans, generous padding."""
    fig.update_layout(
        height=height,
        paper_bgcolor=theme.surface,
        plot_bgcolor=theme.surface,
        font=dict(family='system-ui, -apple-system, "Segoe UI", sans-serif', size=13,
                  color=theme.text),
        margin=dict(l=8, r=8, t=8, b=8),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                    title_text="", font=dict(color=theme.text_secondary),
                    traceorder="normal"),  # stacked bars otherwise list the legend reversed
        hoverlabel=dict(bgcolor=theme.surface, bordercolor=theme.axis,
                        font=dict(color=theme.text)),
    )  # fmt: skip
    axis = dict(
        gridcolor=theme.grid,
        linecolor=theme.axis,
        zerolinecolor=theme.axis,
        tickfont=dict(color=theme.text_secondary),
        title_font=dict(color=theme.text_secondary),
    )
    fig.update_xaxes(**axis)
    fig.update_yaxes(**axis)
    return fig
