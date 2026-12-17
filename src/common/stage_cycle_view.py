"""Shared Streamlit rendering for the Weinstein stage-cycle reads, used by
Market Pulse (one index) and Sector Screening (per sector) so both pages show
the four indicators identically."""
from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from src.common.charts import PLOTLY_CONFIG, stage_cycle_chart

SLOPE_TEXT = {"up": "Rising", "down": "Falling", "flat": "Flat"}


def mi_duration_text(br: dict) -> str:
    """'since <date> · N trading days (M weekly bars)'; prefixed with
    '≥'/'before' when the run predates the fetched history."""
    if br["mi_since_capped"]:
        return (f"since before {br['mi_since']:%Y-%m-%d} · ≥{br['mi_days_on_side']} trading days "
                f"(≥{br['mi_weeks_on_side']} weekly bars)")
    return (f"since {br['mi_since']:%Y-%m-%d} · {br['mi_days_on_side']} trading days "
            f"({br['mi_weeks_on_side']} weekly bars)")


def render_cycle_metrics(r: dict) -> None:
    """The four metric tiles: price vs WMA30, WMA30 slope, A/D line,
    Momentum Index. `r` = one result from stage_cycle._cycle_for()."""
    tr, br = r["trend"], r["breadth"]
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        if tr:
            side = "Above" if tr["above"] else "Below"
            st.metric(f"1. Price vs WMA30 — {side}", f"{tr['distance_pct']:+.2f}%",
                      f"{side.lower()} for {tr['weeks_on_side']} wk", delta_color="off")
            st.caption(f"Price {tr['price']:,.2f} · WMA30 {tr['wma']:,.2f}")
        else:
            st.warning("Price / WMA30 unavailable.")
    with col2:
        if tr:
            st.metric("2. WMA30 slope", SLOPE_TEXT[tr["slope"]],
                      f"{tr['slope_change_pct']:+.2f}% / wk · {tr['slope_weeks']} wk", delta_color="off")
        else:
            st.warning("WMA30 slope unavailable.")
    with col3:
        if br:
            trend = "Rising" if br["ad_rising_10w"] else "Falling"
            vs_ma = "above" if br["ad_above_ma30"] else "below"
            st.metric("3. A/D line (10 wk)", trend, f"{br['ad_change_10w']:+,.0f} net · {vs_ma} 30-wk MA",
                      delta_color="off")
            div = r.get("divergence")
            if div == "negative":
                st.caption("Negative divergence: price near 52-wk high, A/D line is not.")
            elif div == "positive":
                st.caption("Positive divergence: price near 52-wk low, A/D line holding up.")
            elif br["ad_at_high"]:
                st.caption("A/D line at a 52-week high.")
        else:
            st.warning("A/D line unavailable.")
    with col4:
        if br:
            side = "Above 0" if br["mi_above_zero"] else "Below 0"
            st.metric(f"4. Momentum Index — {side}", f"{br['mi_now']:+.1f}", mi_duration_text(br),
                      delta_color="off")
        else:
            st.warning("Momentum Index unavailable.")


def render_cycle_chart(r: dict, breadth_label: str) -> None:
    if r["weekly"] is None or r["weekly"].empty:
        st.warning(f"{r['ticker']}: weekly price data unavailable.")
        return
    st.plotly_chart(
        stage_cycle_chart(r["ticker"], r["weekly"], r["trend"]["wma_series"] if r["trend"] else None,
                          r["breadth"], breadth_label=breadth_label),
        width="stretch", config=PLOTLY_CONFIG,
    )


def sector_summary_table(rows: list[dict]) -> pd.DataFrame:
    """One row per sector with the four reads — sorted strongest first
    (by % distance from WMA30)."""
    out = []
    for r in rows:
        tr, br = r["trend"], r["breadth"]
        out.append({
            "Sector": r["sector"],
            "ETF": r["ticker"],
            "vs WMA30 %": None if not tr else round(tr["distance_pct"], 2),
            "Side (wk)": None if not tr else f"{'Above' if tr['above'] else 'Below'} ({tr['weeks_on_side']})",
            "WMA30 slope (wk)": None if not tr else f"{SLOPE_TEXT[tr['slope']]} ({tr['slope_weeks']})",
            "A/D 10 wk": None if not br else f"{'Rising' if br['ad_rising_10w'] else 'Falling'} ({br['ad_change_10w']:+,.0f})",
            "A/D vs 30-wk MA": None if not br or br["ad_above_ma30"] is None else ("Above" if br["ad_above_ma30"] else "Below"),
            "Momentum Index": None if not br else round(br["mi_now"], 2),
            "MI side": None if not br else f"{'Above' if br['mi_above_zero'] else 'Below'} 0",
            "MI weeks": None if not br else f"{'≥' if br['mi_since_capped'] else ''}{br['mi_weeks_on_side']}",
            "MI since": None if not br else f"{'before ' if br['mi_since_capped'] else ''}{br['mi_since']:%Y-%m-%d}",
            "Stocks": r.get("breadth_n", 0),
        })
    df = pd.DataFrame(out)
    return df.sort_values("vs WMA30 %", ascending=False, na_position="last").reset_index(drop=True)
