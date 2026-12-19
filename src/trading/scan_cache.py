"""
Streamlit-layer cache for the Trading Scanner page's full-pool scan, so that
picking another stock or searching doesn't rescan ~500 tickers. The CLIs call
report.scan_universe directly and don't use this module.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from src.common.config import load_config
from src.common.data_fetch import get_price_histories
from src.trading import indicators as ind
from src.trading.report import broad_returns_from, scan_universe
from src.trading.screen_tables import benchmark_status

_CACHE_CFG = load_config().get("cache", {})


class _Degraded(Exception):
    """Carries a scan out of the cached function without it being stored."""

    def __init__(self, scan: dict):
        super().__init__("degraded scan")
        self.scan = scan


def week_state(now: pd.Timestamp) -> str:
    """"<week ending>:open|closed" for the trading week `now` falls in. Part of
    the cache key, so a scan never outlives the Friday close or a new week."""
    local = now.tz_convert(ind.MARKET_TZ)
    days_to_friday = 4 - local.weekday()  # negative on Sat/Sun: the Friday just past
    friday = pd.Timestamp(local.date()) + pd.Timedelta(days=days_to_friday)
    return f"{friday.date()}:{'open' if ind.is_week_open(friday, now) else 'closed'}"


def degraded_reason(results: pd.DataFrame, max_missing_pct: float = 5) -> Optional[str]:
    """Why a scan is too incomplete to keep: "prices" = too many tickers without
    price data, "benchmark" = SPY missing or behind; None = fine."""
    if results.empty:
        return "prices"
    if "error" in results.columns and results["error"].notna().mean() * 100 > max_missing_pct:
        return "prices"
    return "benchmark" if benchmark_status(results) else None


def _run_scan(tickers: tuple[str, ...], cfg: dict, timeframe: str) -> dict:
    price_data = get_price_histories(list(tickers))
    broad_returns = broad_returns_from(price_data)
    results = scan_universe(list(tickers), cfg, timeframe, price_data, broad_returns)
    fetched = [d.attrs["fetched_at"] for d in price_data.values() if d is not None and "fetched_at" in d.attrs]
    return {
        "results": results,
        "broad_returns": broad_returns,
        "scanned_at": pd.Timestamp.now(tz="UTC"),
        "prices_from": min(fetched, default=None),
        "degraded": degraded_reason(results, cfg.get("cache", {}).get("scan_max_missing_pct", 5)),
    }


@st.cache_data(ttl=_CACHE_CFG.get("scan_ttl_minutes", 30) * 60, max_entries=4, show_spinner=False)
def _cached_scan(tickers: tuple[str, ...], cfg: dict, timeframe: str, week: str) -> dict:
    scan = _run_scan(tickers, cfg, timeframe)
    if scan["degraded"]:
        raise _Degraded(scan)  # st.cache_data doesn't store a call that raised
    return scan


def get_scan(tickers: list[str], cfg: dict, timeframe: str, now: Optional[pd.Timestamp] = None) -> dict:
    """{"results", "broad_returns", "scanned_at", "prices_from", "degraded"} —
    cached unless degraded, which is recomputed on every call."""
    now = now if now is not None else pd.Timestamp.now(tz="UTC")
    try:
        return _cached_scan(tuple(tickers), cfg, timeframe, week_state(now))
    except _Degraded as exc:
        return exc.scan


def refresh(tickers: list[str], cfg: dict) -> None:
    """Re-downloads prices older than cache.scan_refresh_min_age_minutes (a
    failed download keeps the old ones) and drops the cached scans."""
    max_age_hours = cfg.get("cache", {}).get("scan_refresh_min_age_minutes", 15) / 60
    get_price_histories(sorted({*tickers, cfg.get("benchmark_ticker", "SPY")}), ttl_hours=max_age_hours)
    _cached_scan.clear()
