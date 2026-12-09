"""ChessPulse dashboard entry point: page config and navigation.

Run:  uv run chesspulse dashboard     (or: uv run streamlit run dashboard/app.py)

- Population (overview.py): the Lichess open-database sample, from the dbt analytics marts.
- Player report (player.py): one player's games from the Lichess or chess.com API, measured
  against that population.
"""

import streamlit as st

st.set_page_config(page_title="ChessPulse", page_icon="♟", layout="wide")

page = st.navigation(
    [
        st.Page("overview.py", title="Population", icon=":material/insights:", default=True),
        st.Page("player.py", title="Player report", icon=":material/person_search:",
                url_path="player"),  # fmt: skip
    ],
    position="top",
)
page.run()
