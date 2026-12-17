import streamlit as st

from src.common.config import load_config
from src.common.charts import PLOTLY_CONFIG, render_price_chart, stage_cycle_chart
from src.common.checklist import render_trend_template_checklist
from src.common.format import fmt_pct, verdict_badge
from src.market.overview import build_market_pulse
from src.market.stage_cycle import build_stage_cycle

st.title("Market Pulse")

cfg = load_config()

index_options = ["SPY", "QQQ", "IWM", "DIA"]
selected_index = st.pills(
    "Index to track — price chart and market health are shown for it",
    index_options,
    selection_mode="single",
    default="SPY",
)

with st.spinner("Loading market data..."):
    pulse = build_market_pulse(cfg, [selected_index or "SPY"])

st.subheader("Market Stage Cycle — weekly (Weinstein)")
with st.spinner("Computing S&P 500 breadth (first load ~1 min, then cached 30 min)..."):
    sc = build_stage_cycle(cfg, selected_index or "SPY")
tr, br = sc["trend"], sc["breadth"]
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
        arrow = {"up": "Rising", "down": "Falling", "flat": "Flat"}[tr["slope"]]
        st.metric("2. WMA30 slope", arrow, f"{tr['slope_change_pct']:+.2f}% / wk · {tr['slope_weeks']} wk",
                  delta_color="off")
    else:
        st.warning("WMA30 slope unavailable.")
with col3:
    if br:
        trend = "Rising" if br["ad_rising_10w"] else "Falling"
        vs_ma = "above" if br["ad_above_ma30"] else "below"
        st.metric("3. A/D line (10 wk)", trend, f"{br['ad_change_10w']:+,.0f} net · {vs_ma} 30-wk MA",
                  delta_color="off")
        div = sc["divergence"]
        if div == "negative":
            st.caption("Negative divergence: index near 52-wk high, A/D line is not.")
        elif div == "positive":
            st.caption("Positive divergence: index near 52-wk low, A/D line holding up.")
        elif br["ad_at_high"]:
            st.caption("A/D line at a 52-week high.")
    else:
        st.warning("A/D line unavailable.")
with col4:
    if br:
        side = "Above 0" if br["mi_above_zero"] else "Below 0"
        st.metric(f"4. Momentum Index — {side}", f"{br['mi_now']:+.1f}",
                  f"since {br['mi_since']:%Y-%m-%d} · {br['mi_days_on_side']} trading days ({br['mi_weeks_on_side']} weekly bars)",
                  delta_color="off")
    else:
        st.warning("Momentum Index unavailable.")
if sc["weekly"] is not None:
    st.plotly_chart(stage_cycle_chart(sc["ticker"], sc["weekly"], tr["wma_series"] if tr else None, br),
                    width="stretch", config=PLOTLY_CONFIG)
cap = (f"Weekly bars; the latest bar is the current, still-open week. Breadth = {sc['breadth_n']} current "
       "S&P 500 members (in-house; no free NYSE A/D feed), so it carries survivorship bias. "
       "Momentum Index = 200-day MA of daily net advances.")
if br:
    cap += f" Breadth data through {br['last_date']:%Y-%m-%d}."
    if not sc["breadth_fresh"]:
        cap += " Showing cached breadth — live fetch failed."
st.caption(cap)

st.divider()
st.subheader("Market Health — Minervini Trend Template")
market_health = pulse["market_health"]
for ticker, mh in market_health.items():
    if mh.get("error"):
        st.warning(f"{ticker}: market health unavailable — {mh['error']}")
        continue
    st.metric(f"{ticker} Trend Template match", fmt_pct(mh["match_pct"], 2))
    verdict = "Confirmed uptrend" if mh["match_pct"] >= 70 else "Mixed / not confirmed"
    kind = "good" if mh["match_pct"] >= 70 else "neutral"
    verdict_badge(verdict, kind)
    with st.expander(f"{ticker} — per-criterion detail"):
        render_trend_template_checklist(mh["results"])

st.divider()
st.subheader("Index charts")
for ticker, df in pulse["index_charts"].items():
    if df is None or df.empty:
        st.warning(f"{ticker}: price data unavailable.")
        continue
    render_price_chart(df, ticker)
