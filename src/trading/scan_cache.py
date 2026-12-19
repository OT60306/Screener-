"""
Streamlit-layer cache for the Trading Scanner page's full-pool scan, so that
picking another stock or searching doesn't rescan ~500 tickers. The CLIs call
report.scan_universe directly and don't use this module.

State here is per process, shared by every browser session.
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter
from typing import Optional

import pandas as pd
import streamlit as st

from src.common.cache import get_cached
from src.common.config import load_config
from src.common.data_fetch import (
    PRICE_TTL_HOURS, Cooldown, DownloadLimit, get_price_histories, get_price_history, price_source_answers,
)
from src.trading import indicators as ind
from src.trading.report import broad_returns_from, scan_universe
from src.trading.screen_tables import benchmark_status

_CACHE_CFG = load_config().get("cache", {})

_clock = time.monotonic  # patched in tests

# One pool download at a time: a refresh waits for a running scan's download
# (and then finds those prices fresh), and a second refresh for the first.
_download_lock = threading.Lock()
# Part of the scan cache key. A refresh bumps it, so a scan that started before
# the refresh stores its result under a key nobody reads any more.
_generation = 0
_last_refresh: Optional[dict] = None
# Only for this page's downloads: everything else calls data_fetch without a limit
_cooldown = Cooldown(_CACHE_CFG.get("download_cooldown_seconds", 60))
_degraded_scans: dict[tuple, tuple[float, dict]] = {}  # key -> (expiry on _clock, scan)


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


def missing_tickers(results: pd.DataFrame) -> list[str]:
    if "error" not in results.columns:
        return []
    return results.loc[results["error"].notna(), "ticker"].tolist()


def degraded_reason(
    results: pd.DataFrame, max_missing_pct: float = 5, benchmark: Optional[str] = None
) -> Optional[str]:
    """Why a scan is too incomplete to keep: "prices" = too many tickers without
    price data, "benchmark" = SPY missing or behind (`benchmark` says which);
    None = fine."""
    if results.empty or len(missing_tickers(results)) / len(results) * 100 > max_missing_pct:
        return "prices"
    return "benchmark" if benchmark else None


def _benchmark(cfg: dict) -> str:
    return cfg.get("benchmark_ticker", "SPY")


def download_limit(cfg: dict) -> DownloadLimit:
    """A fresh bound for one action on the page (scan, refresh, search, stock
    detail). They share the page's cooldown."""
    cache_cfg = cfg.get("cache", {})
    return DownloadLimit(
        max_failures=cache_cfg.get("download_max_failures", 30),
        max_seconds=cache_cfg.get("download_max_seconds", 300),
        cooldown=_cooldown,
    )


def price_source_down(ticker: str, cfg: dict, limit: DownloadLimit) -> bool:
    """For a ticker about to be looked up: is the source known to be down, or,
    if the ticker needs a download, does it fail to answer for the benchmark?
    Asked first because on a dead network yfinance takes ~27 s to give up on a
    symbol it hasn't seen before, ~4 s on the benchmark."""
    if _cooldown.source_down():
        return True
    if _cooldown.covers(ticker) or get_cached("trading", f"price_{ticker}", PRICE_TTL_HOURS) is not None:
        return False
    if not price_source_answers(_benchmark(cfg), limit):
        _cooldown.add_source()
    return _cooldown.source_down()


def _check_source(tickers: tuple[str, ...], cfg: dict, limit: DownloadLimit) -> None:
    """Loads the benchmark and, only if its download fails, the first two
    tickers; if those fail too the source is down and the batch isn't started.
    One at a time, because yfinance queues failing connections: reaching
    download_max_failures on a dead network takes over a minute."""
    for ticker in (_benchmark(cfg), *tickers[:2]):
        failures = limit.failures
        get_price_history(ticker, limit=limit)
        if limit.failures == failures:
            return  # downloaded, or still in the disk cache
    limit.give_up()


def _catch_up_benchmark(price_data: dict, cfg: dict, limit: DownloadLimit) -> bool:
    """Re-downloads the benchmark if it ends on an earlier day than most stocks
    do — it was cached before a session they already have — and returns whether
    it is still behind. A few halted or just-listed stocks don't change what
    most stocks' last day is. The download is skipped when its download
    is only minutes old, so a lag on Yahoo's side costs one request per
    benchmark_refetch_min_age_minutes, not one per scan."""
    last_days = Counter(d.index[-1].date() for d in price_data.values() if d is not None and not d.empty)
    bench_df = get_price_history(_benchmark(cfg), limit=limit)
    if not last_days or bench_df is None or bench_df.empty:
        return False  # missing, not behind: benchmark_status reports that
    stocks_day = last_days.most_common(1)[0][0]
    if bench_df.index[-1].date() < stocks_day:
        min_age = cfg.get("cache", {}).get("benchmark_refetch_min_age_minutes", 5)
        bench_df = get_price_history(_benchmark(cfg), ttl_hours=min_age / 60, limit=limit)
    return bench_df is not None and not bench_df.empty and bench_df.index[-1].date() < stocks_day


def _run_scan(tickers: tuple[str, ...], cfg: dict, timeframe: str) -> dict:
    with _download_lock:
        limit = download_limit(cfg)
        _check_source(tickers, cfg, limit)
        price_data = get_price_histories(list(tickers), limit=limit)
        bench_behind = _catch_up_benchmark(price_data, cfg, limit)
    broad_returns = broad_returns_from(price_data, limit)
    results = scan_universe(list(tickers), cfg, timeframe, price_data, broad_returns, limit)
    # "stale" in benchmark_status means a whole week behind; a day matters too
    bench = benchmark_status(results) or ("stale" if bench_behind else None)
    fetched = [d.attrs["fetched_at"] for d in price_data.values() if d is not None and "fetched_at" in d.attrs]
    return {
        "results": results,
        "broad_returns": broad_returns,
        "scanned_at": pd.Timestamp.now(tz="UTC"),
        "prices_from": min(fetched, default=None),
        "prices_to": max(fetched, default=None),
        "missing": missing_tickers(results),
        "benchmark": bench,  # None | "missing" | "stale"
        "degraded": degraded_reason(results, cfg.get("cache", {}).get("scan_max_missing_pct", 5), bench),
    }


def _recent_degraded(key: tuple) -> Optional[dict]:
    expiry, scan = _degraded_scans.get(key, (0.0, None))
    return scan if scan is not None and _clock() < expiry else None


def _key(tickers: tuple[str, ...], cfg: dict, timeframe: str, week: str, generation: int) -> tuple:
    return tickers, json.dumps(cfg, sort_keys=True, default=str), timeframe, week, generation


@st.cache_data(ttl=_CACHE_CFG.get("scan_ttl_minutes", 30) * 60, max_entries=4, show_spinner=False)
def _cached_scan(tickers: tuple[str, ...], cfg: dict, timeframe: str, week: str, generation: int) -> dict:
    key = _key(tickers, cfg, timeframe, week, generation)
    # st.cache_data runs one call per key at a time: a session that waited for
    # another's degraded scan gets that one instead of repeating it
    scan = _recent_degraded(key)
    if scan is None:
        scan = _run_scan(tickers, cfg, timeframe)
        if not scan["degraded"]:
            return scan
        now = _clock()
        for old in [k for k, (expiry, _) in list(_degraded_scans.items()) if expiry <= now]:
            _degraded_scans.pop(old, None)
        _degraded_scans[key] = (now + cfg.get("cache", {}).get("scan_degraded_ttl_seconds", 90), scan)
    raise _Degraded(scan)  # st.cache_data doesn't store a call that raised


def get_scan(tickers: list[str], cfg: dict, timeframe: str, now: Optional[pd.Timestamp] = None) -> dict:
    """{"results", "broad_returns", "scanned_at", "prices_from", "prices_to",
    "missing", "benchmark", "degraded"}. A degraded scan is kept for
    cache.scan_degraded_ttl_seconds only, then computed again."""
    now = now if now is not None else pd.Timestamp.now(tz="UTC")
    args = (tuple(tickers), cfg, timeframe, week_state(now), _generation)
    recent = _recent_degraded(_key(*args))
    if recent is not None:
        return recent
    try:
        return _cached_scan(*args)
    except _Degraded as exc:
        return exc.scan


def last_refresh_outcome() -> Optional[dict]:
    """What the latest refresh() in this process returned."""
    return _last_refresh["outcome"] if _last_refresh else None


def refresh(tickers: list[str], cfg: dict) -> dict:
    """Re-downloads prices older than cache.scan_refresh_min_age_minutes, then
    drops the cached scans. The benchmark is tried first: if that fails nothing
    else is downloaded and the current scan stays. Returns
    {"status": "updated" | "partial" | "failed", "failed": tickers still on
    older (or no) prices, "no_prices": those that had none before either,
    "total", "downloaded", "stopped": None | "failures" | "time",
    "finished_at"}. Only "no_prices" left over in a refresh that wasn't stopped
    counts as "updated": permanently bad symbols."""
    global _generation, _last_refresh
    asked_at = _clock()
    pool = tuple(sorted(set(tickers)))
    with _download_lock:
        last = _last_refresh
        if last and last["pool"] == pool and last["ended"] > asked_at:
            return last["outcome"]  # someone else's refresh finished while this one waited

        _cooldown.clear()
        limit = download_limit(cfg)
        started = pd.Timestamp.now(tz="UTC")
        outcome = {"status": "failed", "failed": len(pool), "total": len(pool), "downloaded": 0, "stopped": None,
                   "no_prices": 0}
        probe = get_price_history(_benchmark(cfg), ttl_hours=0, limit=limit)  # 0 = always from the network
        if probe is not None and probe.attrs["fetched_at"] >= started:
            max_age = pd.Timedelta(minutes=cfg.get("cache", {}).get("scan_refresh_min_age_minutes", 15))
            prices = get_price_histories(list(pool), ttl_hours=max_age / pd.Timedelta(hours=1), limit=limit)
            fetched = [d.attrs["fetched_at"] for d in prices.values() if d is not None]
            outcome["failed"] = len(pool) - sum(at >= started - max_age for at in fetched)
            outcome["downloaded"] = sum(at >= started for at in fetched)
            # a failed download falls back to the stored price, so None = there never was one
            outcome["no_prices"] = len(pool) - len(fetched)
            outcome["stopped"] = limit.reason
            if outcome["failed"] < len(pool):
                only_bad_symbols = outcome["failed"] == outcome["no_prices"] and limit.reason is None
                outcome["status"] = "updated" if only_bad_symbols else "partial"
                _generation += 1
        else:
            _cooldown.add_source()  # the rescan below the button must not try the whole pool
        outcome["finished_at"] = pd.Timestamp.now(tz="UTC")
        _last_refresh = {"pool": pool, "ended": _clock(), "outcome": outcome}
    if outcome["status"] != "failed":
        _cached_scan.clear()
    return outcome
