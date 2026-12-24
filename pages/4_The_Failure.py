import pandas as pd
import streamlit as st

from src.common.charts import render_price_chart
from src.common.config import load_config
from src.common.data_fetch import get_info
from src.common.format import fmt
from src.common.market_index import get_broad_market_universe, get_sp500_sector_map
from src.common.stage_cycle_view import SLOPE_TEXT, render_weekly_reads
from src.common.universe import load_universe
from src.market.stage_cycle import STAGE_NAMES
from src.trading.failure import _cfg, apply_short_filter, fetch_short_info, technical_candidates
from src.trading.report import stock_detail
from src.trading.scan_cache import download_limit, get_scan

TIMEFRAME = "week"

st.title("The Failure — short-side candidates")

cfg = load_config()
fc = _cfg(cfg)
benchmark = cfg.get("benchmark_ticker", "SPY")

st.caption(
    "Weekly timeframe, same scan and prices as the Trading Scanner. Both tables require: 50-day average volume ≥ "
    f"{fc['min_avg_volume_50d']:,.0f} shares a day, price ≥ ${fc['min_price']:g}, price **below** the 30-week WMA, "
    f"Mansfield RS (vs {benchmark}) **below 0 or pointing down**, and a short interest ratio (days to cover) "
    f"**below {fc['max_short_ratio']:g}**. Stocks with no short-interest data are left out. Weakest first "
    "(lowest RS Rating, then Mansfield RS). For research and planning only — not a trade instruction."
)

universe = load_universe(cfg.get("universe_file", "data/universe.csv"))
scan_pool = sorted(set(universe) | set(get_broad_market_universe()))
with st.spinner(f"Scanning {len(scan_pool)} tickers on weekly bars — shares the Trading Scanner's cached scan..."):
    scan = get_scan(scan_pool, cfg, TIMEFRAME)
results = scan["results"]
if scan["prices_to"] is not None:
    st.caption(f"Prices downloaded up to {scan['prices_to'].tz_convert('America/New_York'):%Y-%m-%d %H:%M} New York. "
               "Use Refresh data on the Trading Scanner to download newer prices.")
if scan["missing"]:
    st.info(f"No price data for {len(scan['missing'])} of {len(results)} tickers; they can't appear here.")
if scan["benchmark"] == "missing":
    st.warning(f"{benchmark} price data is unavailable, so Mansfield RS can't be calculated and both tables are "
               "empty — that does not mean no stock qualifies.")
elif scan["benchmark"] == "stale":
    st.warning(f"{benchmark} prices end before the stocks' do, so Mansfield RS is out of date.")

cands = technical_candidates(results, cfg)
need = sorted(set(cands["stage4"]["ticker"]) | set(cands["stage3"]["ticker"]))


@st.cache_data(ttl=15 * 60, show_spinner=False)
def _short_info(tickers: tuple[str, ...]) -> tuple[dict, int]:
    # a rerun (e.g. picking another stock below) reuses this instead of reading ~100 files or retrying failures
    return fetch_short_info(list(tickers), get_info)


with st.spinner(f"Loading short-interest data for {len(need)} candidates (cached for a week after the first load)..."):
    short, short_failed = _short_info(tuple(need))
if need and short_failed > len(need) / 2:
    st.warning(f"Short-interest data could not be loaded for {short_failed} of {len(need)} candidates (the data "
               "source may be limiting requests). They are left out, so the tables below are incomplete — "
               "an empty table does not mean no stock qualifies. Results are kept for about 15 minutes, so try again after that.")
elif short_failed:
    st.caption(f"Short-interest data could not be loaded for {short_failed} of {len(need)} candidates; they are left out.")
sp500_sectors = get_sp500_sector_map()
if not sp500_sectors:
    st.warning("The S&P 500 sector list is unavailable right now, so most stocks show as Unclassified.")
sectors = {**cfg.get("trading", {}).get("weekly", {}).get("sector_leaders", {}).get("other_tickers", {}), **sp500_sectors}


def _signed(v, suffix=""):
    return "n/a" if v is None or v != v else f"{v:+.2f}{suffix}"


def _level(row, name):
    if row.get("levels_evaluated") is not True:
        return "n/a"
    price = row.get(f"{name}_price")
    return "none" if price is None or price != price else f"{price:,.2f} ({row[f'{name}_pct']:+.1f}%)"


def _date(v):
    return "n/a" if v is None or v is pd.NaT or v != v else f"{v:%Y-%m-%d}"


def _volume(v):
    if v is None or v != v:
        return "n/a"
    return f"{v / 1e6:,.1f}M"


def _slope(row):
    s = SLOPE_TEXT.get(row.get("wma30_slope"), "n/a")
    w = row.get("wma30_slope_weeks")
    return s if w is None or w != w else f"{s} ({int(w)} wk)"


def _format(df: pd.DataFrame) -> pd.DataFrame:
    out = []
    for row in df.to_dict("records"):
        stage = row.get("stage")
        out.append({
            "Ticker": row["ticker"],
            "Sector": sectors.get(row["ticker"], "Unclassified"),
            "Last Close": fmt(row.get("last_close"), 2),
            "Stage": f"{int(stage)} {STAGE_NAMES[int(stage)]}" if stage in STAGE_NAMES else "n/a",
            "vs WMA30 %": _signed(row.get("vs_wma30_pct"), "%"),
            "WMA30 slope": _slope(row),
            "Mansfield RS": _signed(row.get("mansfield_rs")),
            "Mansfield dir": SLOPE_TEXT.get(row.get("mansfield_direction"), "n/a"),
            "RS Rating": fmt(row.get("rs_rating"), 1),
            "From 52-wk high": _signed(row.get("pct_from_52w_high"), "%"),
            "Below 40-wk SMA": {True: "✓", False: "✗"}.get(row.get("below_40wk_sma"), "–"),
            "Down/Up vol (10 wk)": fmt(row.get("down_up_volume_ratio"), 2),
            "Avg vol 50d": _volume(row.get("avg_volume_50d")),
            "Avg $ vol 50d": "n/a" if row.get("avg_dollar_volume_50d") is None or row.get("avg_dollar_volume_50d") != row.get("avg_dollar_volume_50d")
                             else f"${row['avg_dollar_volume_50d'] / 1e6:,.0f}M",
            "Short ratio (days)": fmt(row.get("short_ratio"), 2),
            "Short % float": fmt(row.get("short_pct_float"), 1),
            "Short data date": _date(row.get("short_date")),
            "Short check": "⚠ suspect" if row.get("short_suspect") is True else "ok",
            "Support": _level(row, "support"),
            "Resistance": _level(row, "resistance"),
            "Next earnings": "not listed" if _date(row.get("next_earnings")) == "n/a" else _date(row.get("next_earnings")),
        })
    return pd.DataFrame(out)


def _section(title: str, explain: str, key: str):
    res = apply_short_filter(cands[key], short, cfg)
    table = res["table"]
    st.subheader(f"{title} ({len(table)})")
    st.caption(explain)
    if scan["benchmark"] == "stale" and not table.empty:
        st.caption(f"⚠ {benchmark} prices are out of date, so the Mansfield RS values and the 'Mansfield RS below 0 "
                   "or pointing down' rule in this table may be off — recheck them before acting.")
    if table.empty:
        st.info("No stock passes every rule right now." if scan["benchmark"] != "missing"
                else "Not evaluated — no benchmark data.")
    else:
        st.dataframe(_format(table), hide_index=True, width="stretch")
    left = []
    if res["too_high"]:
        left.append(f"{len(res['too_high'])} with short ratio ≥ {fc['max_short_ratio']:g}")
    if res["no_data"]:
        left.append(f"{len(res['no_data'])} with no short-interest data ({', '.join(res['no_data'][:8])}"
                    + (", ..." if len(res["no_data"]) > 8 else "") + ")")
    n_suspect = int(table["short_suspect"].fillna(False).astype(bool).sum()) if "short_suspect" in table else 0
    if n_suspect:
        st.caption(f"⚠ {n_suspect} row(s) marked 'suspect': short ratio below {fc['suspect_max_short_ratio']:g} days "
                   f"or short below {fc['suspect_max_short_pct_float']:g}% of float — unusually low for a liquid stock, "
                   "so the figure may be a Yahoo data error. Check the short interest elsewhere before relying on it.")
    if left:
        st.caption(f"{len(cands[key])} passed the volume, price and trend rules; left out: " + "; ".join(left) + ".")
    return table


t4 = _section(
    "1. Stage 4 — Declining",
    f"Price below a falling WMA30 and RS Rating below {fc['stage4_max_rs_rating']:g}. 'WMA30 slope' shows how many "
    "weeks it has been falling: a small number means it has only just turned down.",
    "stage4",
)
t3 = _section(
    "2. Stage 3 — Topping (watchlist)",
    "Price below a flat WMA30 that has not turned down yet — possible tops to watch before a Stage 4 breakdown.",
    "stage3",
)

dates = [v for v in (r.get("short_date") for r in short.values()) if v is not None]
old_dates = [d for d in dates if d < pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=30)]
st.caption(
    "**Short ratio** = shares sold short ÷ average daily volume (days to cover), from Yahoo Finance; exchanges "
    "publish it twice a month and it is kept up to a week here, so check 'Short data date' on each row"
    + (f" — dates here run {min(dates):%Y-%m-%d} to {max(dates):%Y-%m-%d}" if dates else "")
    + (f", {len(old_dates)} older than 30 days" if old_dates else "")
    + ". **Down/Up vol** = average volume of down weeks ÷ up weeks over the last "
    f"{fc['volume_weeks']} completed weeks (above 1 = heavier selling). **Resistance** = nearest swing high above "
    "the price — a common reference for a stop. **Next earnings** = an event risk for a short position; "
    "'not listed' means Yahoo shows no upcoming date, not that there is none. **Avg vol 50d** includes today's "
    "bar while the market is open, so a stock near the volume floor can drop in and out during the day."
)

st.divider()
st.subheader("Stock detail")
choices = list(t4["ticker"]) + [t for t in t3["ticker"] if t not in set(t4["ticker"])]
if not choices:
    st.info("No stocks to inspect.")
else:
    selected = st.selectbox("Choose a stock", choices)
    detail = stock_detail(selected, cfg, TIMEFRAME, broad_returns=scan["broad_returns"], limit=download_limit(cfg))
    if detail.get("error"):
        st.warning(detail["error"])
    else:
        render_weekly_reads(detail["weekly_reads"], benchmark, role_note=(
            "Stage, WMA30 and Mansfield RS decide both tables on this page; support / resistance is informational."))
        render_price_chart(detail["price_history"], selected, detail["pivot"], ema_spans=(10, 30, 40),
                           display_bars=104, timeframe_label="2Y, weekly", weekly_reads=detail["weekly_reads"])
