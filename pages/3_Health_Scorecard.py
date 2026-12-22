import streamlit as st

from src.common.charts import (
    PLOTLY_CONFIG, STAGE_COLORS, money_flow_chart, rotation_map_chart, sector_performance_heatmap,
    sector_strength_chart,
)
from src.common.config import load_config
from src.common.stage_cycle_view import render_cycle_chart, render_cycle_metrics, sector_summary_table
from src.market.sector_rotation import sector_rotation_rows
from src.market.stage_cycle import STAGE_NAMES, build_sector_cycles

st.title("Sector Screening")

cfg = load_config()
rc = cfg.get("stage_cycle", {}).get("rotation", {})

with st.spinner("Loading sector ETFs and S&P 500 breadth (first load ~1 min, then cached)..."):
    sectors = build_sector_cycles(cfg)
rows = sectors["sectors"]
bench = sectors["benchmark"]


def _names(items: list[dict], no_cmf_note: bool = False) -> str:
    return ", ".join(
        f"{r['sector']} ({r['etf']})" + (" (no CMF)" if no_cmf_note and r.get("cmf") is None else "")
        for r in items
    ) or "None right now"


if not rows:
    st.warning("No sectors configured (config.yaml → stage_cycle.sectors).")
else:
    rot = sector_rotation_rows(rows, sectors["benchmark_daily"], cfg)

    # ---------------------------------------------------------- summary
    st.subheader("Sector Rotation — where the money is moving")
    frames = [r.get("daily") for r in rows] + [sectors["benchmark_daily"]]
    fetched = [d.attrs.get("fetched_at") for d in frames if d is not None]
    fetched = [t for t in fetched if t is not None]
    st.caption(
        f"Near real-time: prices refresh every {float(cfg.get('stage_cycle', {}).get('price_ttl_hours', 0.25)) * 60:.0f} "
        "min from Yahoo Finance (quotes are about 15 min delayed). This week's bar is still open, so this week's "
        "points move during the session. Each ticker refreshes on its own, so sector and "
        f"{bench} prices can be a few minutes apart."
        + (f" Oldest price download {min(fetched).tz_convert('Asia/Bangkok'):%Y-%m-%d %H:%M} Bangkok time." if fetched else "")
    )
    if sectors["benchmark_daily"] is None:
        st.warning(f"{bench} data is unavailable, so the rotation map, strength and return-vs-{bench} reads "
                   "can't be computed. Stage and money flow are still shown.")
    lag_rows = [r for r in rot if r["benchmark_lags"]]
    # a lag inside the same week is just a day (each ticker's cache refreshes on its own)
    lagging = [r for r in lag_rows if r["relative_as_of"] is None or r["relative_as_of"] < r["as_of"]]
    if lag_rows and not lagging:
        st.caption(f"{bench}'s latest daily bar is a day behind some sector ETFs; Today and this week's reads use "
                   "the latest day both have.")
    if lagging:
        dates = sorted({r["relative_as_of"] for r in lagging if r["relative_as_of"] is not None})
        st.warning(
            f"{bench} price history ends before the sector ETFs' (live {bench} download failed, older cached data used). "
            "Rotation map, strength and return-vs-" + bench + " reads"
            + (f" are as of the week ending {dates[0]:%Y-%m-%d}" if dates else " may be out of date")
            + ", not this week."
        )
    no_rotation = [r for r in rot if r["quadrant"] is None]
    rotation_ok = len(no_rotation) < len(rot)
    if not rotation_ok and sectors["benchmark_daily"] is not None:
        st.warning(f"No sector has enough price history shared with {bench} to place it on the rotation map, "
                   "so the rotation summary shows n/a.")

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**💰 Money rotating in**")
        st.write(_names([r for r in rot if r["flow"] == "Inflow"], no_cmf_note=True) if rotation_ok else "n/a")
        st.caption("Improving or Leading on the map, momentum rising this week, and Chaikin money flow above 0 "
                   "(or not available — marked \"no CMF\").")
    with c2:
        st.markdown("**💪 Strongest — Leading**")
        st.write(_names(sorted([r for r in rot if r["quadrant"] == "Leading"], key=lambda r: -(r["mansfield"] or 0)))
                 if rotation_ok else "n/a")
        st.caption(f"Beating {bench} and still gaining.")
    with c3:
        st.markdown("**⚠️ Weakest — Lagging**")
        st.write(_names(sorted([r for r in rot if r["quadrant"] == "Lagging"], key=lambda r: r["mansfield"] or 0))
                 if rotation_ok else "n/a")
        st.caption(f"Trailing {bench} and still losing ground.")
    out_now = [r for r in rot if r["flow"] == "Outflow"]
    if out_now:
        st.markdown(f"**Money rotating out:** {_names(out_now, no_cmf_note=True)}")
    if no_rotation and rotation_ok:
        st.caption(f"Rotation unavailable (not enough shared {bench} history or price data missing): {_names(no_rotation)}")

    st.markdown("**Stage of each sector (Weinstein, weekly)**")
    cols = st.columns(4)
    for stage, col in zip((1, 2, 3, 4), cols):
        with col:
            members = [r for r in rot if r["stage"] == stage]
            st.markdown(f"<span style='color:{STAGE_COLORS[stage]};font-weight:700'>Stage {stage} — "
                        f"{STAGE_NAMES[stage]}</span> ({len(members)})", unsafe_allow_html=True)
            st.write("\n".join(f"- {r['sector']} ({r['etf']})" for r in members) or "—")
    unknown = [r for r in rot if r["stage"] is None]
    if unknown:
        st.caption(f"Stage unavailable: {_names(unknown)}")

    # ---------------------------------------------------------- charts
    if any(r["rrg_tail"] is not None for r in rot):
        st.plotly_chart(rotation_map_chart(rot, bench), width="stretch", config=PLOTLY_CONFIG, theme=None)
    with st.expander("How to read the rotation map"):
        st.markdown(
            f"- **Right of center** = the sector has been beating {bench} (RS-Ratio above 100); "
            f"**left** = trailing it.\n"
            "- **Above center** = that relative strength is improving (RS-Momentum above 100); **below** = fading.\n"
            "- Sectors usually move **clockwise**: Improving → Leading → Weakening → Lagging → Improving. "
            "A trail heading up-and-right means money is rotating into the sector; down-and-left means out of it.\n"
            f"- RS = ETF ÷ {bench}. RS-Ratio = 100 × RS ÷ its {rc.get('ratio_weeks', 26)}-week average. "
            f"RS-Momentum = 100 × RS-Ratio ÷ RS-Ratio {rc.get('momentum_weeks', 4)} weeks earlier. "
            "This is an in-house approximation of a Relative Rotation Graph, not the licensed RRG® calculation."
        )

    if any(r["mansfield"] is not None for r in rot):
        st.plotly_chart(sector_strength_chart(rot, bench), width="stretch", config=PLOTLY_CONFIG, theme=None)
    if any(r["cmf"] is not None for r in rot):
        st.plotly_chart(money_flow_chart(rot, int(rc.get("cmf_days", 20))), width="stretch", config=PLOTLY_CONFIG, theme=None)
    st.caption(
        f"Mansfield RS = ETF/{bench} ratio vs its 52-week average (above 0 = outperforming). "
        "Chaikin Money Flow weighs each day's volume by where the close sits in the day's range — a proxy "
        "for buying/selling pressure, not actual fund-flow data (not freely available)."
    )

    ordered = sorted(rot, key=lambda r: -(r["performance"].get("1M") if r["performance"].get("1M") is not None
                                          else float("-inf")))
    if sectors["benchmark_daily"] is not None:
        st.plotly_chart(sector_performance_heatmap(ordered, bench), width="stretch", config=PLOTLY_CONFIG, theme=None)
        st.caption(f"Sorted by 1M. Each cell = sector ETF return minus {bench} return over that window; "
                   "Today = latest daily bar; 1W counts from last Friday's close, so early in the week it matches Today.")

    # ---------------------------------------------------------- stage cycle detail (existing)
    st.divider()
    st.subheader("Sector Stage Cycle — weekly (Weinstein)")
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
