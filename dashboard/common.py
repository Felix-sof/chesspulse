"""Pieces shared by the dashboard pages."""

from __future__ import annotations

import streamlit as st
from theme import DARK, DARK_CB, LIGHT, LIGHT_CB, Theme


def colorblind_toggle() -> Theme:
    """The colorblind switch, kept in the URL (?cb=1) and in the session, so it survives a
    reload, a shared link and moving between pages. Returns the theme to draw with."""
    dark = getattr(st.context.theme, "type", "dark") == "dark"
    default = st.session_state.get("_cb", st.query_params.get("cb") == "1")
    on = st.toggle(
        "Colorblind mode",
        value=default,
        help="Okabe–Ito colors validated for red-green and blue-yellow color blindness, plus "
        "dash patterns, marker shapes and value labels, so no chart relies on color alone.",
    )
    st.session_state["_cb"] = on
    st.query_params["cb"] = "1" if on else "0"
    if on:
        return DARK_CB if dark else LIGHT_CB
    return DARK if dark else LIGHT
