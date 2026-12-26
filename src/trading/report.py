"""
Runs the full Trend Template + CANSLIM scan across a universe and produces
the ranked table Page 2 displays (and the per-ticker detail view).
"""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import pandas as pd
import streamlit as st

from src.common.data_fetch import DownloadLimit, get_price_history, get_price_histories, get_info, get_financial_statements, get_quarterly_income_statement
from src.common.market_index import get_broad_market_universe
from src.trading import indicators as ind
from src.trading import trend_template as tt
from src.trading import canslim as cs
from src.trading.market_health import evaluate_market_health
from src.trading.screening_stages import stage1_liquidity, stage4_entry_trigger
from src.trading.vcp import vcp_analysis
from src.trading.failure import failure_columns
from src.trading.weekly_reads import scan_columns, weekly_reads
from src.trading.patterns.detect_all import detect_all_patterns, detected_pattern_short_labels


def _weighted_returns_for(tickers: list[str], limit: Optional[DownloadLimit] = None) -> dict[str, float]:
    return _weighted_returns(get_price_histories(tickers, limit=limit))


def _weighted_returns(price_data: dict[str, Optional[pd.DataFrame]]) -> dict[str, float]:
    weighted_returns = {}
    for t, df in price_data.items():
        if df is None or df.empty:
            continue
        wr = ind.weighted_return(df)
        # defensive: a NaN weighted_return (e.g. from a stray NaN price bar
        # slipping through) must never poison this ticker's own rank entry —
        # excluded here even though get_price_history now drops incomplete
        # in-progress-session rows at the source
        if wr is not None and not math.isnan(wr):
            weighted_returns[t] = wr
    return weighted_returns


@st.cache_data(ttl=3600, show_spinner=False)
def _broad_market_weighted_returns() -> dict[str, float]:
    """The expensive, shared part of RS ranking: weighted_return for every
    ticker in the broad market universe (~500+ tickers). Cached at the
    Streamlit layer (not just the underlying per-ticker price cache) so this
    is computed once per hour and reused across every caller in that window
    — the full scan, each stock-detail ticker switch, and every search —
    instead of once per interaction. Fetched in parallel via
    get_price_histories, the other half of the cold-scan speedup."""
    return _weighted_returns_for(get_broad_market_universe())


def broad_returns_from(
    price_data: dict[str, Optional[pd.DataFrame]], limit: Optional[DownloadLimit] = None
) -> dict[str, float]:
    """Same as _broad_market_weighted_returns, but reusing daily prices the
    caller already loaded instead of reading every ticker a second time."""
    broad = get_broad_market_universe()
    loaded = {**price_data, **get_price_histories([t for t in broad if t not in price_data], limit=limit)}
    return _weighted_returns({t: loaded[t] for t in broad})


def _rs_ratings_for(
    tickers: list[str], cfg: dict, broad_returns: Optional[dict[str, float]] = None,
    limit: Optional[DownloadLimit] = None,
) -> dict[str, float]:
    """RS Rating must be a percentile rank against a broad market cross-
    section, not just whatever small watchlist is being scanned — ranking a
    handful of already-strong momentum names only against each other
    structurally inflates scores (the top 20% of any list scores ~80+ by
    construction, regardless of how those names actually compare to the
    market). This ranks `tickers` within the union of `tickers` and the full
    S&P 500 + NASDAQ-100 constituent list (see src/common/market_index.py) —
    the broadest free cross-section available without a paid data feed."""
    if broad_returns is None:
        broad_returns = _broad_market_weighted_returns()
    extra_tickers = [t for t in tickers if t not in broad_returns]
    extra_returns = _weighted_returns_for(extra_tickers, limit) if extra_tickers else {}
    all_returns = {**broad_returns, **extra_returns}
    return ind.rs_rating(all_returns)


def _weekly_overrides(trading_cfg: dict) -> dict:
    """Used for timeframe='week' (the Trading Scanner page): config.yaml's trading.weekly
    block holds week-scaled windows for trend_template/pivot/liquidity/
    entry_trigger/vcp. RS Rating is deliberately left out — see the comment
    in config.yaml, it's timeframe-independent."""
    return trading_cfg.get("weekly", {})


def _resolve_timeframe_cfg(trading_cfg: dict, timeframe: str) -> dict:
    """Returns {trend_cfg, pivot_cfg, liquidity_cfg, entry_trigger_cfg, vcp_cfg}
    for the requested timeframe ('day' or 'week')."""
    if timeframe == "week":
        weekly = _weekly_overrides(trading_cfg)
        return {
            "trend_cfg": weekly.get("trend_template", {}),
            "pivot_cfg": weekly.get("pivot", trading_cfg.get("pivot", {})),
            "liquidity_cfg": weekly.get("liquidity", trading_cfg.get("liquidity", {})),
            "entry_trigger_cfg": weekly.get("entry_trigger", trading_cfg.get("entry_trigger", {})),
            "vcp_cfg": weekly.get("vcp", trading_cfg.get("vcp", {})),
        }
    return {
        "trend_cfg": trading_cfg.get("trend_template", {}),
        "pivot_cfg": trading_cfg.get("pivot", {}),
        "liquidity_cfg": trading_cfg.get("liquidity", {}),
        "entry_trigger_cfg": trading_cfg.get("entry_trigger", {}),
        "vcp_cfg": trading_cfg.get("vcp", {}),
    }


def _bars(daily_df: Optional[pd.DataFrame], timeframe: str) -> tuple[Optional[pd.DataFrame], bool]:
    """(bars for the timeframe, whether the last one is a still-open week).
    Judged at the time the prices were fetched, not now: Friday-midday prices
    read from cache after the close still hold only part of Friday's volume.
    Day mode never flags its last bar."""
    if timeframe != "week":
        return daily_df, False
    df = ind.resample_weekly(daily_df)
    if df is None or df.empty:
        return df, False
    fetched_at = daily_df.attrs.get("fetched_at")
    return df, ind.is_week_open(df.index[-1], fetched_at if fetched_at is not None else pd.Timestamp.now(tz="UTC"))


def _vdu_week(df: pd.DataFrame, last_bar_open: bool) -> Optional[str]:
    """Week-ending date of the bar VDU reads as "the latest week"."""
    done = ind.completed_bars(df, last_bar_open)
    return None if done.empty else ind.date_str(done.index[-1])


def scan_universe(
    tickers: list[str], cfg: Optional[dict] = None, timeframe: str = "day",
    price_data: Optional[dict[str, Optional[pd.DataFrame]]] = None,
    broad_returns: Optional[dict[str, float]] = None,
    limit: Optional[DownloadLimit] = None,
) -> pd.DataFrame:
    """`timeframe`: 'day' (default) or 'week' — resamples every fetched price
    series to weekly bars and swaps in config.yaml's trading.weekly windows
    before running the same Trend Template/VCP/Stage 1/4 pipeline. RS Rating
    always ranks off daily data regardless of timeframe (see config.yaml).
    'week' rows also carry the weekly_reads columns; 'day' rows
    don't, so scan_export.py's JSON schema is unaffected by them.
    `price_data` (daily, by ticker) and `broad_returns` (broad_returns_from)
    let a caller that already has them skip loading them again. `limit` bounds
    the price downloads; the CLIs leave it out, so every ticker is tried."""
    cfg = cfg or {}
    trading_cfg = cfg.get("trading", {})
    rs_min = trading_cfg.get("rs_rating_min", 70)
    tf_cfg = _resolve_timeframe_cfg(trading_cfg, timeframe)
    trend_cfg, pivot_cfg = tf_cfg["trend_cfg"], tf_cfg["pivot_cfg"]
    liquidity_cfg, entry_trigger_cfg, vcp_cfg = tf_cfg["liquidity_cfg"], tf_cfg["entry_trigger_cfg"], tf_cfg["vcp_cfg"]

    if price_data is None:
        price_data = get_price_histories(tickers, limit=limit)
    rs_ratings = _rs_ratings_for(tickers, cfg, broad_returns, limit)
    benchmark_df, _ = _bars(get_price_history(cfg.get("benchmark_ticker", "SPY"), limit=limit), timeframe)

    index_trend = evaluate_market_health(cfg.get("benchmark_ticker", "SPY"), trend_cfg, timeframe, limit)
    rsi_period = int(cfg.get("rsi", {}).get("period", 14))

    rows = []
    for t in tickers:
        df, last_bar_open = _bars(price_data.get(t), timeframe)
        if df is None or df.empty:
            rows.append({"ticker": t, "match_pct": None, "rs_rating": None, "error": "no price data", "patterns": "-"})
            continue

        rs_value = rs_ratings.get(t)
        trend_result = tt.evaluate_all(df, rs_value, {**trend_cfg, "rs_rating_min": rs_min})
        pivot_info = ind.find_pivot_breakout(df, **pivot_cfg)
        liquidity = stage1_liquidity(ind.completed_bars(df, last_bar_open), liquidity_cfg)
        entry_trigger = stage4_entry_trigger(df, pivot_info, entry_trigger_cfg, last_bar_open)
        vcp = vcp_analysis(df, benchmark_df, rs_value, vcp_cfg, last_bar_open)
        patterns_label = detected_pattern_short_labels(df, trading_cfg, timeframe, last_bar_open)

        rows.append(
            {
                "ticker": t,
                "match_pct": trend_result["match_pct"],
                "evaluated_pct": trend_result["evaluated_pct"],
                "rs_rating": round(rs_value, 1) if rs_value is not None else None,
                "trend_checks": trend_result["results"],
                "pivot_price": pivot_info["pivot_price"],
                "breakout": pivot_info["breakout"],
                "ema_trend": pivot_info["ema_trend"],
                "last_close": pivot_info["latest_close"],
                "market_health_match_pct": index_trend.get("match_pct"),
                "avg_volume_10d": liquidity["avg_volume_10d"],
                "liquidity_passed": liquidity["passed"],
                "vdu_ratio_pct": entry_trigger["volume_dry_up"]["ratio_pct"],
                "vdu_passed": entry_trigger["volume_dry_up"]["is_vdu"],
                "vcp_contractions": vcp["contraction_count_label"],
                "vcp_tightening": vcp["progressive_tightening"],
                "vcp_final_vdu_pct": vcp["final_contraction_vdu"]["ratio_pct"],
                "vcp_pivot_price": vcp["pivot_price"],
                "vcp_breakout_vol_confirmed": vcp["breakout_volume_confirmed"],
                "vcp_rs_line_new_high": vcp["rs_line_new_high"],
                "vcp_market_leader": vcp["market_leader"],
                "patterns": patterns_label,
                **({"vdu_week": _vdu_week(df, last_bar_open),
                    "rsi_week": ind.latest(ind.rsi(df["Close"], rsi_period)),
                    "rsi_day": ind.latest(ind.rsi(price_data[t]["Close"], rsi_period)), **scan_columns(weekly_reads(df, benchmark_df, cfg)),
                    **failure_columns(price_data.get(t), df, last_bar_open,
                                      int(cfg.get("failure", {}).get("volume_weeks", 10)))}
                   if timeframe == "week" else {}),
            }
        )

    out = pd.DataFrame(rows)
    if "match_pct" in out.columns:
        out = out.sort_values("match_pct", ascending=False, na_position="last")
    return out.reset_index(drop=True)


def stock_detail(
    ticker: str, cfg: Optional[dict] = None, timeframe: str = "day",
    broad_returns: Optional[dict[str, float]] = None,
    limit: Optional[DownloadLimit] = None,
    fundamentals: bool = True,
) -> dict:
    """Full detail for Page 2's per-stock drill-down (and reused by Page 3's
    entry-timing section). `timeframe`: 'day' or 'week' — see scan_universe.
    CANSLIM (fundamentals-driven + a daily up-on-volume check) always reads
    the original daily price series regardless of the chart's timeframe.
    `fundamentals=False` skips the company info and statement downloads, for a
    batch over every ticker: `info` is None and the CANSLIM parts that need
    them read None."""
    cfg = cfg or {}
    trading_cfg = cfg.get("trading", {})
    rs_min = trading_cfg.get("rs_rating_min", 70)
    tf_cfg = _resolve_timeframe_cfg(trading_cfg, timeframe)
    trend_cfg, pivot_cfg = tf_cfg["trend_cfg"], tf_cfg["pivot_cfg"]
    liquidity_cfg, entry_trigger_cfg, vcp_cfg = tf_cfg["liquidity_cfg"], tf_cfg["entry_trigger_cfg"], tf_cfg["vcp_cfg"]

    daily_df = get_price_history(ticker, limit=limit)
    if daily_df is None or daily_df.empty:
        return {"ticker": ticker, "error": "no price data"}
    df, last_bar_open = _bars(daily_df, timeframe)
    if df is None or df.empty:
        return {"ticker": ticker, "error": "no price data"}

    info, stmts, quarterly_income_stmt = None, {}, []
    if fundamentals:
        # independent network reads (each cached for a week, never raising)
        with ThreadPoolExecutor(max_workers=3) as executor:
            info_f = executor.submit(get_info, ticker)
            stmts_f = executor.submit(get_financial_statements, ticker)
            quarterly_f = executor.submit(get_quarterly_income_statement, ticker)
        info, stmts, quarterly_income_stmt = info_f.result(), stmts_f.result(), quarterly_f.result()
    wr = ind.weighted_return(daily_df)
    rs_value = _rs_ratings_for([ticker], cfg, broad_returns, limit).get(ticker)

    trend_result = tt.evaluate_all(df, rs_value, {**trend_cfg, "rs_rating_min": rs_min})
    index_trend = evaluate_market_health(cfg.get("benchmark_ticker", "SPY"), trend_cfg, timeframe, limit)
    canslim_result = cs.evaluate_all(
        daily_df, stmts.get("income_stmt", []), info, rs_value, index_trend,
        quarterly_income_stmt_records=quarterly_income_stmt,
    )
    pivot_info = ind.find_pivot_breakout(df, **pivot_cfg)
    liquidity = stage1_liquidity(ind.completed_bars(df, last_bar_open), liquidity_cfg)
    entry_trigger = stage4_entry_trigger(df, pivot_info, entry_trigger_cfg, last_bar_open)
    benchmark_df, _ = _bars(get_price_history(cfg.get("benchmark_ticker", "SPY"), limit=limit), timeframe)
    vcp = vcp_analysis(df, benchmark_df, rs_value, vcp_cfg, last_bar_open)
    patterns = detect_all_patterns(df, trading_cfg, timeframe, last_bar_open)

    return {
        "ticker": ticker,
        "price_history": df,
        "trend_template": trend_result,
        "canslim": canslim_result,
        "pivot": pivot_info,
        "weighted_return": wr,
        "info": info,
        "stage1_liquidity": liquidity,
        "stage4_entry_trigger": entry_trigger,
        "vcp": vcp,
        "patterns": patterns,
        "vdu_week": _vdu_week(df, last_bar_open) if timeframe == "week" else None,
        "week_open": last_bar_open,
        "weekly_reads": weekly_reads(df, benchmark_df, cfg) if timeframe == "week" else None,
    }
