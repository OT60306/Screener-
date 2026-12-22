import pandas as pd
import streamlit as st

from src.common.config import load_config
from src.common.universe import load_universe
from src.common.market_index import get_broad_market_universe, get_sp500_sector_map
from src.common.charts import render_price_chart
from src.common.checklist import TREND_TEMPLATE_LABELS_WEEKLY, render_checklist
from src.common.format import fmt, fmt_pct, fmt_mixed, render_kv_rows, stage_header, status_badge_html, verdict_badge
from src.common.stage_cycle_view import SLOPE_TEXT, render_weekly_reads
from src.market.stage_cycle import STAGE_NAMES
from src.trading.report import scan_universe, stock_detail
from src.trading.scan_cache import download_limit, get_scan, last_refresh_outcome, price_source_down, refresh
from src.trading.screen_tables import build_tables, detail_tickers, sector_leaders

TIMEFRAME = "week"  # this page is weekly-only

st.title("Trading Scanner — Minervini Trend Template + O'Neil CANSLIM")

cfg = load_config()

st.caption(
    "**Weekly timeframe** — the Trend Template (10/30/40-week SMAs), breakout, VDU, VCP and patterns are all read "
    "on weekly bars (week ending Friday). RS Rating is still a 12-month performance rank from daily data, and "
    "CANSLIM's own price/volume checks also use daily data. During a trading week, the latest bar covers only the "
    "days traded so far: price reads use it, while volume dry-up (VDU) and average volume use completed weeks only."
)

cache_cfg = cfg.get("cache", {})
pivot_cfg = cfg.get("trading", {}).get("weekly", {}).get("pivot", {})
breakout_rule = (f"a close above the highest high of the {pivot_cfg.get('base_window')} weeks before this one, on "
                 f"volume over {pivot_cfg.get('breakout_volume_multiple')}x those weeks' average")

universe = load_universe(cfg.get("universe_file", "data/universe.csv"))
broad_market = get_broad_market_universe()  # full S&P 500 + NASDAQ-100, cached ~30 days
# Scan the watchlist merged with the full S&P 500 + NASDAQ-100 constituent
# list — the broadest free cross-section this project can pull without a
# paid data feed (see src/common/market_index.py). RS Rating is ranked
# against this same broad pool (see _rs_ratings_for in src/trading/report.py).
scan_pool = sorted(set(universe) | set(broad_market))
rs_rating_display_min = 89
min_avg_volume_10d = cfg.get("trading", {}).get("weekly", {}).get("liquidity", {}).get("min_avg_volume_10d", 350_000)

st.caption(
    f"Scanning {len(scan_pool)} tickers — {len(universe)}-ticker watchlist merged with the full "
    f"S&P 500 + NASDAQ-100 ({len(broad_market)} tickers, deduplicated). **Stage 1 — Liquidity Filter:** "
    f"average weekly volume over the last 2 completed weeks > {min_avg_volume_10d:,.0f} shares (required for all three tables). First run fetches price history for "
    f"every ticker (a few minutes); prices are then kept for {cache_cfg.get('trading_ttl_hours')} hours and the "
    f"finished scan for {cache_cfg.get('scan_ttl_minutes')} minutes."
)

scan_info, refresh_col = st.columns([4, 1])
if refresh_col.button("Refresh data", help="Downloads prices older than "
                      f"{cache_cfg.get('scan_refresh_min_age_minutes')} minutes again, then rescans."):
    with st.spinner("Downloading prices..."):
        # a click during the download reruns the page from the top once it ends,
        # so the outcome is picked up below from last_refresh_outcome()
        st.session_state["refresh_asked_at"] = pd.Timestamp.now(tz="UTC")
        refresh(scan_pool, cfg)

with st.spinner(f"Scanning {len(scan_pool)} tickers on weekly bars — first run can take a few minutes, then it's cached..."):
    scan = get_scan(scan_pool, cfg, TIMEFRAME)
results = scan["results"]

def _time_text(ts):
    """New York time, plus the viewer's own zone when the browser reports one."""
    if ts is None:
        return "n/a"
    text, zone = f"{ts.tz_convert('America/New_York'):%Y-%m-%d %H:%M} New York", st.context.timezone
    return text if zone in (None, "", "America/New_York") else f"{text} / {ts.tz_convert(zone):%Y-%m-%d %H:%M} {zone}"

prices_text = _time_text(scan["prices_from"])
if prices_text != _time_text(scan["prices_to"]):
    prices_text += f" to {_time_text(scan['prices_to'])}"
scan_info.caption(f"Prices downloaded {prices_text} · tables calculated from them {_time_text(scan['scanned_at'])}")

outcome, asked_at = last_refresh_outcome(), st.session_state.get("refresh_asked_at")
if outcome and asked_at is not None and outcome["finished_at"] >= asked_at:
    stopped = {"failures": " The download was stopped early because the price source stopped responding.",
               "time": " The download was stopped early because it took too long."}.get(outcome["stopped"], "")
    shown = f"prices from {prices_text}" if scan["prices_from"] is not None else "no prices: none are stored yet"
    if outcome["status"] == "updated":
        if st.session_state.get("refresh_shown") != outcome["finished_at"]:  # once, not on every later click
            no_prices = outcome["no_prices"]
            recent = outcome["total"] - outcome["downloaded"] - no_prices
            st.success(f"Prices updated: {outcome['downloaded']} of {outcome['total']} tickers downloaded"
                       + (f"; {recent} were already recent" if recent else "")
                       + (f"; {no_prices} had no prices before and still have none" if no_prices else "") + ".")
    elif scan["prices_from"] is not None and scan["prices_from"] > outcome["finished_at"]:
        del st.session_state["refresh_asked_at"]  # every price is newer than that refresh
    elif outcome["status"] == "partial":
        st.warning(f"Prices partly updated: {outcome['failed']} of {outcome['total']} tickers could not be downloaded "
                   f"and keep their earlier prices, if any.{stopped}")
    else:
        st.error(f"Refresh failed: prices could not be downloaded.{stopped} Showing {shown}.")
    st.session_state["refresh_shown"] = outcome["finished_at"]

if scan["missing"]:
    names = ", ".join(scan["missing"][:10]) + (", ..." if len(scan["missing"]) > 10 else "")
    missing_text = f"No price data for {len(scan['missing'])} of {len(results)} tickers ({names})"
    if scan["degraded"] == "prices":
        st.warning(f"{missing_text}, so these tables are incomplete.")
    else:
        st.info(f"{missing_text}. They can't appear in any table.")
if scan["degraded"]:
    st.caption(f"This incomplete scan is kept for {cache_cfg.get('scan_degraded_ttl_seconds')} seconds; the next change "
               "on the page after that tries again.")

tables = build_tables(results, rs_rating_display_min)
benchmark, bench_status = cfg.get("benchmark_ticker", "SPY"), scan["benchmark"]
no_prices_at_all = len(scan["missing"]) == len(results)
not_evaluated = ("Not evaluated — no price data." if no_prices_at_all
                 else "Not evaluated — no benchmark data." if bench_status == "missing" else None)
if bench_status == "missing":
    st.warning(f"{benchmark} price data is unavailable, so Mansfield RS can't be calculated. "
               "Tables 1 and 3 can't be evaluated right now — empty does not mean no stock qualifies.")
elif bench_status == "stale":
    st.warning(f"{benchmark} prices end before the stocks' do, so Mansfield RS is out of date. "
               "Tables 1 and 3 may be missing stocks or include ones that no longer qualify.")

def _check_mark(v):
    if v is True:
        return "✓"
    if v is False:
        return "✗"
    return "–"

def _signed(v, suffix=""):
    return "n/a" if v is None or v != v else f"{v:+.2f}{suffix}"  # v != v: NaN

def _level_text(row, name):
    if row.get("levels_evaluated") is not True:
        return "n/a"
    price = row[f"{name}_price"]
    return "none" if price is None or price != price else f"{price:,.2f} ({row[f'{name}_pct']:+.1f}%)"

# column key -> (header, formatter); support/resistance are built per row in _format_table
COLUMNS = {
    "ticker": ("Ticker", str),
    "match_pct": ("Match %", lambda v: fmt_pct(v, 2)),
    "rs_rating": ("RS Rating", lambda v: fmt(v, 2)),
    "breakout": ("Breakout", _check_mark),
    "last_close": ("Last Close", lambda v: fmt(v, 2)),
    "stage": ("Stage", lambda v: f"{int(v)} {STAGE_NAMES[int(v)]}" if v in STAGE_NAMES else "n/a"),
    "vs_wma30_pct": ("vs WMA30 %", lambda v: _signed(v, "%")),
    "wma30_slope": ("WMA30 slope", lambda v: SLOPE_TEXT.get(v, "n/a")),
    "mansfield_rs": ("Mansfield RS", _signed),
    "mansfield_direction": ("Mansfield direction", lambda v: SLOPE_TEXT.get(v, "n/a")),
    "support": ("Support", str),
    "resistance": ("Resistance", str),
    "vdu_passed": ("VDU", _check_mark),
    "vcp_contractions": ("VCP Waves", lambda v: v),
    "patterns": ("Patterns", lambda v: v if isinstance(v, str) else "-"),
}
STAGE2_COLS = ["ticker", "last_close", "stage", "vs_wma30_pct", "wma30_slope", "mansfield_rs", "mansfield_direction",
               "support", "resistance"]
MINERVINI_COLS = ["ticker", "match_pct", "rs_rating", "breakout", "last_close", "stage", "mansfield_rs",
                  "mansfield_direction", "vdu_passed", "vcp_contractions", "patterns"]
MATCH_COLS = list(COLUMNS)

def _format_table(df, cols):
    rows = df.to_dict("records")
    for row in rows:
        row["support"], row["resistance"] = _level_text(row, "support"), _level_text(row, "resistance")
    # .get: an error-only scan result can lack any of these columns
    return pd.DataFrame([{COLUMNS[c][0]: COLUMNS[c][1](row.get(c)) for c in cols} for row in rows])

def _color_check(v):
    if v == "✓":
        return "color: #8FD19E; font-weight: 700;"
    if v == "✗":
        return "color: #E38B8B;"
    return ""

def _show_table(df, cols):
    table = _format_table(df, cols)
    marks = [c for c in ("Breakout", "VDU") if c in table.columns]
    st.dataframe(table.style.map(_color_check, subset=marks) if marks else table, width='stretch', hide_index=True)

search_query = st.text_input(
    "Search ticker",
    placeholder="e.g. NVDA",
    help="Looks up any ticker — not just the pre-scanned pool — and checks it against all three tables.",
).strip().upper()
searched = None
if search_query:
    # reuse the pool's own row so the verdicts can't disagree with the tables
    search_result = results[results["ticker"] == search_query]
    source_down = False
    if search_result.empty:
        search_limit = download_limit(cfg)
        with st.spinner(f"Scanning {search_query}..."):
            source_down = price_source_down(search_query, cfg, search_limit)
            search_result = scan_universe([search_query], cfg, TIMEFRAME, broad_returns=scan["broad_returns"],
                                          limit=search_limit)
    if search_result.empty or isinstance(search_result.iloc[0].get("error"), str):
        if source_down:
            st.warning(f"The price source is unavailable right now, so \"{search_query}\" can't be looked up. "
                       "Try again in about a minute.")
        elif search_query in scan["missing"]:
            st.warning(f"Prices for \"{search_query}\" could not be downloaded for the current scan.")
        else:
            st.warning(f"Could not find price data for \"{search_query}\" — check the ticker symbol.")
    else:
        searched = search_query
        verdict = build_tables(search_result, rs_rating_display_min)
        st.markdown(f"**Search result — {searched}**")
        st.markdown(
            " &nbsp;·&nbsp; ".join(
                f"{name}: {status_badge_html(None if no_prices_at_all or (bench_status == 'missing' and key != 'minervini') else not verdict[key].empty)}"
                for name, key in (("Stage 2 + Mansfield", "stage2"), ("Minervini", "minervini"), ("Match", "match"))
            ),
            unsafe_allow_html=True,
        )
        _show_table(search_result, MATCH_COLS)

st.subheader(f"1. Stage 2 + Mansfield ({len(tables['stage2'])})")
st.caption("Liquidity pass, cycle Stage 2 (price above a rising WMA30), and Mansfield RS above 0 or rising. "
           "Positive and rising first, then by Mansfield RS.")
if tables["stage2"].empty:
    st.info(not_evaluated or "No tickers currently pass these criteria.")
else:
    _show_table(tables["stage2"], STAGE2_COLS)

st.subheader(f"2. Minervini ({len(tables['minervini'])})")
st.caption(f"Liquidity pass and RS Rating > {rs_rating_display_min}, ranked by Match % > VDU > Patterns detected. "
           "Stage and Mansfield RS are shown for reference only.")
vdu_weeks = results["vdu_week"].value_counts() if "vdu_week" in results.columns else pd.Series(dtype=int)
if not vdu_weeks.empty:
    others = int(vdu_weeks.iloc[1:].sum())
    st.caption(f"**VDU** = volume of the last completed week (ending {vdu_weeks.index[0]}"
               + (f"; an earlier or later week for {others} tickers" if others else "")
               + f") vs. the 10 completed weeks' average. **Breakout** = {breakout_rule}.")
if no_prices_at_all:
    st.info(not_evaluated)
elif tables["fallback"] == "liquidity":
    st.warning("No tickers currently pass Stage 1 liquidity. Showing the ranked list without that filter instead.")
elif tables["fallback"] == "rs":
    st.warning(f"No tickers currently pass Stage 1 liquidity and RS Rating > {rs_rating_display_min}. "
               f"Showing the full liquidity-eligible list instead, ranked by Match % > VDU > Patterns.")
if not no_prices_at_all:
    _show_table(tables["minervini_display"], MINERVINI_COLS)
st.caption(
    "**Patterns** = classic O'Neil base shapes currently detected (Cup with Handle, Double Bottom, Ascending "
    "Base, Flat Base, High Tight Flag) — supplementary context only, backtested separately (see the stock "
    "detail view below for each pattern's historical win rate)."
)

leaders_cfg = cfg.get("trading", {}).get("weekly", {}).get("sector_leaders", {})
top_n = leaders_cfg.get("top_n", 5)
st.subheader(f"3. Match — sector leaders ({len(tables['match'])} matches)")
st.caption(f"Tickers that pass both table 1 and table 2, split by GICS sector: the top {top_n} of each sector by "
           "RS Rating, then Mansfield RS. Sectors with the most matches come first. When there are matches, every "
           "sector on Sector Screening is listed, including those with none.")
if tables["match"].empty:
    st.info(not_evaluated or "No tickers currently pass both tables.")
else:
    sp500_sectors = get_sp500_sector_map()
    if not sp500_sectors:
        st.warning("The S&P 500 sector list is unavailable right now, so most matches can't be assigned to a sector. "
                   "Showing all matches in one table instead.")
        _show_table(tables["match"], MATCH_COLS)
    else:
        sectors = {**leaders_cfg.get("other_tickers", {}), **sp500_sectors}
        all_sectors = [item.get("name") for item in cfg.get("stage_cycle", {}).get("sectors", []) if item.get("name")]
        for group in sector_leaders(tables["match"], sectors, top_n, all_sectors):
            shown = len(group["leaders"])
            count = f"top {shown} of {group['total']}" if shown < group["total"] else f"{shown}"
            st.markdown(f"##### {group['sector']} ({count})")
            if group["total"]:
                _show_table(group["leaders"], MATCH_COLS)
            else:
                st.caption("No stock in this sector passes both tables right now.")

st.divider()
st.subheader("Stock detail")

ticker_list = detail_tickers(tables, first=searched)
if not ticker_list:
    st.info("No tickers to inspect.")
else:
    query_ticker = st.query_params.get("ticker")
    default_ticker = searched or query_ticker
    default_idx = ticker_list.index(default_ticker) if default_ticker in ticker_list else 0
    # keyed on the default so a new search or ?ticker= moves the selection
    selected = st.selectbox("Choose a stock", ticker_list, index=default_idx, key=f"detail_{default_ticker}")

    detail = stock_detail(selected, cfg, TIMEFRAME, broad_returns=scan["broad_returns"], limit=download_limit(cfg))
    if detail.get("error"):
        st.warning(detail["error"])
    else:
        reads = detail["weekly_reads"]
        render_weekly_reads(reads, cfg.get("benchmark_ticker", "SPY"))
        col1, col2 = st.columns([2, 1])
        with col1:
            render_price_chart(
                detail["price_history"], selected, detail["pivot"],
                ema_spans=(10, 30, 40), display_bars=104, timeframe_label="2Y, weekly",
                weekly_reads=reads,
            )
        with col2:
            min_match = cfg.get("trading", {}).get("match_score_display_min", 80)

            liquidity = detail.get("stage1_liquidity", {})
            stage_header("Stage 1 — Liquidity Filter", liquidity.get("passed"))
            st.metric("Avg weekly volume (last 2 completed weeks)", fmt(liquidity.get("avg_volume_10d"), 0))
            st.caption(f"Required: > {fmt(liquidity.get('min_required'), 0)} shares per week")

            stage2_pass = detail["trend_template"]["match_pct"] >= min_match
            stage_header("Stage 2 — Uptrend (Trend Template)", stage2_pass)
            render_checklist(detail["trend_template"]["results"], TREND_TEMPLATE_LABELS_WEEKLY)
            st.metric("Match %", fmt_pct(detail['trend_template']['match_pct'], 2))

            entry = detail.get("stage4_entry_trigger", {})
            pivot = detail["pivot"]
            stage_header("Stage 4 — Entry Trigger", pivot.get("breakout"))
            if pivot.get("pivot_price"):
                st.metric("Pivot / entry level", fmt(pivot['pivot_price'], 2))
                st.markdown(status_badge_html(pivot.get("breakout"), "Breakout", "Not broken out yet", "n/a"),
                            unsafe_allow_html=True)
                st.caption(f"Breakout = {breakout_rule}."
                           + (" This week is still open: its volume is only what has traded so far, so a breakout may "
                              "be confirmed later in the week." if detail["week_open"] else ""))
            vdu = entry.get("volume_dry_up", {})
            st.metric("Volume Dry-Up (VDU)", fmt_pct(vdu.get("ratio_pct"), 2))
            st.markdown(status_badge_html(vdu.get("is_vdu")), unsafe_allow_html=True)
            st.caption(f"VDU = volume of the last completed week (ending {detail['vdu_week'] or 'n/a'}) vs. the 10 completed "
                       "weeks' average; pass at ≤ 70%, confirming supply has dried up ahead of a breakout/pocket pivot.")
            pv_confirmed = entry.get("pocket_pivot_volume_confirmed")
            st.caption(f"Pocket-pivot / up-on-volume confirmed: {fmt_mixed(pv_confirmed)}")

            vcp = detail.get("vcp", {})
            contractions = vcp.get("contractions", [])
            count_validation = vcp.get("count_validation", {})
            stage_header("Stage 4 — VCP (Volatility Contraction Pattern) Quality", vcp.get("progressive_tightening"))
            if contractions:
                m1, m2 = st.columns(2)
                m1.metric("Contractions", vcp.get("contraction_count_label", "n/a"))
                with m2:
                    st.markdown("Progressive tightening")
                    st.markdown(status_badge_html(vcp.get("progressive_tightening"), "Yes", "No", "n/a"),
                                unsafe_allow_html=True)

                classification = count_validation.get("classification")
                classification_copy = {
                    "pullback_only": ("Just a pullback (1T) — not yet a VCP base", "bad"),
                    "valid_vcp": ("Standard VCP wave count (2T-4T)", "good"),
                    "long_base": ("Long base (5T) — still usable, but running long", "neutral"),
                    "too_loose": ("Too many waves (6T+) — base too loose to trust, skip", "bad"),
                    "no_contraction": ("No contraction structure detected", "neutral"),
                }
                label, kind = classification_copy.get(classification, ("n/a", "neutral"))
                verdict_badge(label, kind)

                with st.expander(f"Wave-by-wave detail ({len(contractions)} waves)", expanded=True):
                    render_kv_rows([
                        (f"Wave {c['wave']} — {c['high_date']} to {c['low_date']}",
                         f"{fmt(c['high'], 2)} → {fmt(c['low'], 2)}  ({fmt_pct(c['depth_pct'], 2)} depth)")
                        for c in contractions
                    ])
                st.caption("Each wave's Low must sit above the prior wave's Low (Higher Low) and its High must be "
                           "at or below the prior wave's High (Equal High or Lower High) to count as the next "
                           "contraction of this base — a Lower Low, or a Higher High that fails and rolls over, "
                           "resets the count to a fresh Wave 1 instead of extending it. Dates are week-ending Fridays.")

                tightness = vcp.get("final_contraction_tightness", {})
                t1, t2 = st.columns(2)
                t1.metric("Final-contraction depth", fmt_pct(tightness.get("depth_pct"), 2))
                with t2:
                    st.markdown("Tight enough (≤ 10%, ideal ≤ 5%)")
                    if tightness.get("depth_pct") is not None:
                        badge_text = "Ideal" if tightness.get("is_ideal") else ("Pass" if tightness.get("is_tight_enough") else "Fail")
                        st.markdown(status_badge_html(tightness.get("is_tight_enough"), badge_text, "Fail", "n/a"),
                                    unsafe_allow_html=True)
                    else:
                        st.markdown(status_badge_html(None), unsafe_allow_html=True)

                final_vdu = vcp.get("final_contraction_vdu", {})
                st.metric("Final-contraction VDU", fmt_pct(final_vdu.get("ratio_pct"), 2))
                st.markdown(status_badge_html(final_vdu.get("is_vdu")), unsafe_allow_html=True)
                st.caption("Volume during the LAST wave specifically vs. the last 10 completed weeks' average — pass at ≤ 50% "
                           "(stricter than the general Stage 4 VDU above, which reads only the last completed week).")

                vcp_pivot = vcp.get("pivot_price")
                if vcp_pivot is not None:
                    st.metric("VCP pivot (final contraction's high)", fmt(vcp_pivot, 2))
                    st.markdown(status_badge_html(vcp.get("breakout"), "Breakout", "Not broken out yet", "n/a"),
                                unsafe_allow_html=True)
                if vcp.get("breakout"):
                    bv = vcp.get("breakout_volume_confirmed")
                    st.caption(f"Breakout-week volume > 1.5x 10-week average: {fmt_mixed(bv)}")

                rs_line_status = fmt_mixed(vcp.get("rs_line_new_high"))
                leader_status = fmt_mixed(vcp.get("market_leader"))
                st.caption(f"RS Line at/near new high (price vs. SPY, distinct from RS Rating): {rs_line_status} · "
                           f"Market leader (RS Rating ≥ {cfg.get('trading', {}).get('vcp', {}).get('market_leader_rs_min', 90)}): {leader_status}")
                st.caption("VCP wave detection is a best-effort geometric approximation (ZigZag swing detection), "
                           "not a reproduction of any charting tool — treat wave counts/depths as directional.")
            else:
                st.caption("No clear contraction structure detected in the recent price history.")

        patterns = detail.get("patterns", {})
        if patterns:
            with st.expander("Historical pattern signals (supplementary — not a filter)", expanded=False):
                st.caption(
                    "Best-effort geometric detectors for five classic O'Neil base patterns, backtested on "
                    "519 tickers over 10 years of weekly bars. None cleared a 60-70% win rate — four settled "
                    "around 31-36% (High Tight Flag is too rare to score reliably — see below), with wins "
                    "running several times larger than the fixed 8% stop-loss (a trend-following payoff shape, "
                    "not a high-hit-rate one). Shown here as supplementary context only — they do NOT filter "
                    "or reorder the scan tables above."
                )
                pattern_labels = {
                    "cup_with_handle": "Cup with Handle", "double_bottom": "Double Bottom",
                    "ascending_base": "Ascending Base", "flat_base": "Flat Base",
                    "high_tight_flag": "High Tight Flag",
                }
                for key, label in pattern_labels.items():
                    result = patterns.get(key, {})
                    ref = result.get("backtest_reference", {}) or {}
                    found = result.get("found")
                    st.markdown(f"**{label}** &nbsp; {status_badge_html(found, 'Detected', 'Not detected', 'n/a')}",
                                unsafe_allow_html=True)
                    if ref.get("insufficient_sample"):
                        st.caption(
                            f"Backtest reference: only {ref.get('trades')} trades market-wide in the 10-year "
                            "sample — too rare to reliably score (the PDF itself notes this pattern shows up "
                            "\"usually only 1 or 2 occurring in a bull market year\")."
                        )
                    elif ref:
                        st.caption(
                            f"Backtest reference: {ref.get('win_rate_pct')}% win rate, "
                            f"{ref.get('profit_factor')} profit factor over {ref.get('trades')} trades "
                            f"(avg win {ref.get('avg_win_pct')}% / avg loss {ref.get('avg_loss_pct')}%)."
                        )
                    if found:
                        pivot = result.get("pivot_price")
                        breakout = result.get("breakout")
                        final_leg_ready = result.get("final_leg_ready")
                        c1, c2, c3 = st.columns(3)
                        if pivot is not None:
                            c1.metric("Pivot", fmt(pivot, 2))
                        with c2:
                            st.markdown("Breakout")
                            st.markdown(status_badge_html(breakout, "Yes", "Not yet", "n/a"), unsafe_allow_html=True)
                        with c3:
                            st.markdown("Final leg tight + VDU")
                            st.markdown(status_badge_html(final_leg_ready, "Yes", "Not yet", "n/a"), unsafe_allow_html=True)
                        flags = result.get("quality_flags") or []
                        if flags:
                            st.caption("Flags: " + "; ".join(flags))
                    st.divider()

        with st.expander("CANSLIM detail (best-effort — see CLAUDE.md on data limits)"):
            render_kv_rows([
                (k.replace("_", " ").title(), fmt_mixed(v))
                for k, v in detail["canslim"].items()
            ])
