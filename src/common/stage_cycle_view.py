"""Shared Streamlit rendering for the Weinstein stage-cycle reads, used by
Market Pulse (one index) and Sector Screening (per sector) so both pages show
the four indicators identically."""
from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from src.common.charts import PLOTLY_CONFIG, stage_cycle_chart
from src.market.stage_cycle import STAGE_NAMES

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


def _level_tile(name: str, levels: Optional[dict]) -> None:
    if not levels:
        st.metric(name, "n/a")
        st.caption("Not enough weekly history.")
        return
    level = levels[name.lower()]
    if level:
        st.metric(name, f"{level['price']:,.2f}")
        st.caption(f"{level['distance_pct']:+.2f}% from price · week ending {level['date']:%Y-%m-%d}")
        return
    above = name == "Resistance"
    extreme = levels["period_high" if above else "period_low"]
    word = "high" if above else "low"
    st.metric(name, "None")
    if extreme["is_latest_bar"]:
        st.caption(f"No confirmed swing {word} {'above' if above else 'below'} price — this week set a new {word} "
                   "for the ~2 years of history.")
    else:
        st.caption(f"No confirmed swing {word} {'above' if above else 'below'} price. ~2-year {word}: "
                   f"{extreme['price']:,.2f} ({extreme['distance_pct']:+.2f}%, week ending {extreme['date']:%Y-%m-%d}).")


def render_weekly_reads(reads: dict, benchmark: str, role_note: Optional[str] = None) -> None:
    """Trading Scanner stock detail: cycle stage, Mansfield RS, support and
    resistance. `reads` = src/trading/weekly_reads.weekly_reads()."""
    tr, stage, mrs, levels = reads["trend"], reads["stage"], reads["mansfield"], reads["levels"]
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Market cycle stage", f"{stage} — {STAGE_NAMES[stage]}" if stage else "n/a")
        if tr:
            st.caption(f"Price {abs(tr['distance_pct']):.2f}% {'above' if tr['above'] else 'below'} WMA30 "
                       f"({tr['wma']:,.2f}) · WMA30 {SLOPE_TEXT[tr['slope']].lower()} "
                       f"({tr['slope_change_pct']:+.2f}% / wk, {tr['slope_weeks']} wk)")
        else:
            st.caption("Not enough weekly history for WMA30.")
    with col2:
        st.metric(f"Mansfield RS (vs {benchmark})", f"{mrs['value']:+.2f}" if mrs else "n/a")
        if mrs:
            direction = {"up": "line pointing up", "down": "line pointing down", "flat": "line flat"}.get(mrs["direction"])
            st.caption(f"{mrs['side'].title()} · " + (f"{direction} vs. {mrs['direction_weeks']} weeks earlier"
                                                      if direction else "direction n/a")
                       + (f" · as of week ending {mrs['bar_date']:%Y-%m-%d}" if tr and mrs["bar_date"] != tr["bar_date"] else ""))
        else:
            st.caption(f"Not enough weekly history shared with {benchmark}, or {benchmark} data is unavailable.")
    with col3:
        _level_tile("Support", levels)
    with col4:
        _level_tile("Resistance", levels)
    st.caption(
        (role_note or "Stage and Mansfield RS decide the Stage 2 + Mansfield and Match tables; support / resistance "
         "is informational.") + " "
        "**Stage** is a rule-based approximation from price vs. the 30-week WMA and its slope: a Stage 2 pullback below "
        "a still-rising WMA30 will read as Stage 3, and one deep enough to turn WMA30 down as Stage 4. "
        f"**Mansfield RS** compares the stock/{benchmark} price ratio with its own 52-week average (above 0 = "
        "outperforming that average); it is not the RS Rating, which is a percentile rank against other stocks. "
        "**Support / resistance** = the most recent weekly swing low below / swing high above the price, confirmed "
        + (f"once price reversed at least {levels['zigzag_pct_threshold']:g}% from it." if levels else "by a later reversal.")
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
