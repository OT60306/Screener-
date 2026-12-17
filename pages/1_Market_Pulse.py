import streamlit as st

from src.common.config import load_config
from src.common.charts import render_price_chart
from src.common.checklist import render_trend_template_checklist
from src.common.format import fmt_pct, verdict_badge
from src.market.overview import build_market_pulse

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
