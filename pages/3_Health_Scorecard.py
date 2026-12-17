import streamlit as st

from src.common.config import load_config
from src.common.stage_cycle_view import render_cycle_chart, render_cycle_metrics, sector_summary_table
from src.market.stage_cycle import build_sector_cycles

st.title("Sector Screening")

cfg = load_config()

st.subheader("Sector Stage Cycle — weekly (Weinstein)")
with st.spinner("Loading sector ETFs and S&P 500 breadth (first load ~1 min, then cached)..."):
    sectors = build_sector_cycles(cfg)
rows = sectors["sectors"]
if not rows:
    st.warning("No sectors configured (config.yaml → stage_cycle.sectors).")
else:
    st.dataframe(sector_summary_table(rows), hide_index=True, width="stretch")
    st.caption(
        "Price / WMA30 / slope from each sector's SPDR ETF; A/D line and Momentum Index from that sector's "
        "current S&P 500 members (in-house breadth, survivorship bias). Sorted by % distance from WMA30. "
        "Latest weekly bar is the current, still-open week."
        + ("" if sectors["breadth_fresh"] else " Showing cached breadth — live fetch failed.")
    )
    by_name = {r["sector"]: r for r in rows}
    pick = st.selectbox("Sector detail", list(by_name.keys()))
    r = by_name[pick]
    render_cycle_metrics(r)
    render_cycle_chart(r, pick)

