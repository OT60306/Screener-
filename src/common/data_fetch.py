"""
Shared yfinance access layer. Everything else in this project (System A,
System B, Page 1's market health) should fetch price/fundamental data through
here, not by importing yfinance directly, so caching/backoff/degradation stays
in one place.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Callable, Optional

import pandas as pd
import yfinance as yf

from src.common.cache import cached_fetch, cached_fetch_with_time, get_cached, get_cached_even_if_stale, set_cached

PRICE_HISTORY_PERIOD = "2y"  # enough for 200-day SMA + lookback checks
PRICE_TTL_HOURS = 6
# How far "Operating Revenue" may be from the statement's own total and still
# stand in for a missing "Total Revenue" (see _with_total_revenue)
MAX_OPERATING_REVENUE_GAP_PCT = 3.0


_clock = time.monotonic  # patched in tests


class DownloadSkipped(Exception):
    """The download wasn't attempted: cooldown, or its batch has stopped."""


class Cooldown:
    """Remembers recent download failures so they aren't repeated right away,
    per ticker and for the whole source. Belongs to whoever creates it and only
    affects price requests made with a DownloadLimit that carries it."""

    _SOURCE = "*"

    def __init__(self, seconds: float = 60):
        self._seconds = seconds
        self._failed_at: dict[str, float] = {}

    def _recent(self, key: str) -> bool:
        at = self._failed_at.get(key)
        return at is not None and _clock() - at < self._seconds

    def covers(self, ticker: str) -> bool:
        return self._recent(ticker) or self.source_down()

    def source_down(self) -> bool:
        return self._recent(self._SOURCE)

    def add(self, ticker: str) -> None:
        self._failed_at[ticker] = _clock()

    def add_source(self) -> None:
        self.add(self._SOURCE)

    def clear(self) -> None:
        self._failed_at.clear()


class DownloadLimit:
    """Opt-in bound on price downloads, shared by one batch or page action: a
    dead or crawling source ends it early, and tickers not downloaded fall back
    to their cached prices. Stops after `max_failures` failed attempts with no
    success in between (a few bad tickers among good ones never add up to that)
    or after `max_seconds`. `reason`: None, "failures" or "time". With a
    `cooldown`, failures are also remembered for later requests that carry it."""

    def __init__(self, max_failures: int = 30, max_seconds: float = 300, cooldown: Optional[Cooldown] = None):
        self.reason: Optional[str] = None
        self.failures = 0  # in total
        self.cooldown = cooldown if cooldown is not None else Cooldown()
        self._max_failures = max_failures
        self._deadline = _clock() + max_seconds
        self._failures_in_a_row = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def _trip(self, reason: str) -> None:
        if self.reason is None:
            self.reason = reason
            # so that whatever runs right after doesn't start the same download again
            self.cooldown.add_source()
            self._stop.set()

    def stopped(self) -> bool:
        with self._lock:
            if self.reason is None and _clock() >= self._deadline:
                self._trip("time")
        return self._stop.is_set()

    def record(self, ok: bool) -> None:
        with self._lock:
            self.failures += not ok
            self._failures_in_a_row = 0 if ok else self._failures_in_a_row + 1
            if self._failures_in_a_row >= self._max_failures:
                self._trip("failures")

    def give_up(self) -> None:
        """For a caller that has found out by itself that the source is down."""
        with self._lock:
            self._trip("failures")

    def wait(self, seconds: float) -> None:
        """Sleep that ends at once when the batch stops."""
        self._stop.wait(seconds)


def _retry(fn, attempts: int = 3, base_delay: float = 1.0, sleep: Optional[Callable[[float], None]] = None):
    """Without a custom `sleep` it also waits after the last failed attempt. In
    a batch that spaces out the tickers while the source is down, so fewer are
    used up before it is back (the daily export relies on this). A DownloadLimit
    ends such a batch instead, so its own `sleep` skips that wait."""
    for i in range(attempts):
        try:
            return fn()
        except DownloadSkipped:
            raise
        except Exception:  # yfinance raises various network/HTTP errors
            last = i == attempts - 1
            if not (last and sleep):
                (sleep or time.sleep)(base_delay * (2 ** i))
            if last:
                raise


@lru_cache(maxsize=64)
def _parse_dates(dates: tuple) -> pd.DatetimeIndex:
    """Memoized: nearly every ticker shares the same trading dates, and parsing
    them was half the cost of loading a cached price file."""
    return pd.DatetimeIndex(pd.to_datetime(pd.Series(dates), utc=True), name="Date")


def get_price_history(
    ticker: str, ttl_hours: float = PRICE_TTL_HOURS, limit: Optional[DownloadLimit] = None
) -> Optional[pd.DataFrame]:
    """Daily OHLCV history. Returns None (never raises) if unavailable, so a
    bad ticker never crashes a batch scan. `df.attrs["fetched_at"]` is when the
    prices were downloaded, which can be hours before now (cache). Without a
    `limit` a ticker that isn't cached is always tried; see DownloadLimit."""

    def limited_attempt():
        if limit.stopped():
            raise DownloadSkipped(ticker)
        df = None
        try:
            df = yf.Ticker(ticker).history(period=PRICE_HISTORY_PERIOD)
        finally:
            # yfinance turns most connection errors into an empty frame
            limit.record(df is not None and not df.empty)
        return df

    def limited_fetch():
        if limit.cooldown.covers(ticker):
            raise DownloadSkipped(ticker)
        try:
            return to_value(_retry(limited_attempt, sleep=limit.wait))
        except DownloadSkipped:
            raise
        except Exception:
            limit.cooldown.add(ticker)
            raise

    def fetch():
        return to_value(_retry(lambda: yf.Ticker(ticker).history(period=PRICE_HISTORY_PERIOD)))

    def to_value(df):
        if df is None or df.empty:
            raise ValueError(f"empty price history for {ticker}")
        # yfinance can return a partial row for the still-open current session
        # (real Volume, but NaN OHLC) — drop it so no consumer's .iloc[-1]
        # silently poisons into NaN. Dropped before caching so a later refetch
        # after the session closes picks up the completed bar.
        df = df.dropna(subset=["Close"])
        if df.empty:
            raise ValueError(f"empty price history for {ticker} after dropping incomplete rows")
        return df.reset_index().to_dict(orient="list")

    try:
        raw, _fresh, fetched_at = cached_fetch_with_time(
            "trading", f"price_{ticker}", ttl_hours, fetch if limit is None else limited_fetch
        )
        df = pd.DataFrame(raw)
        if "Date" in df.columns:
            df.index = _parse_dates(tuple(df.pop("Date")))
        df.attrs["fetched_at"] = pd.Timestamp(fetched_at, unit="s", tz="UTC")
        return df
    except Exception:
        return None


def price_source_answers(ticker: str, limit: DownloadLimit) -> bool:
    """One small request for a ticker known to exist. Nothing is cached."""
    ok = False
    try:
        ok = not yf.Ticker(ticker).history(period="5d").empty
    except Exception:
        pass
    limit.record(ok)
    return ok


def get_price_history_long(ticker: str, years: int = 10, ttl_hours: float = 720) -> Optional[pd.DataFrame]:
    """Long-history daily OHLCV for backtesting (src/trading/backtest.py) —
    a separate cache namespace/TTL from the live scanner's 2y/6h series so a
    30-day-old backtest snapshot never collides with (or gets evicted by) the
    scanner's fast-refreshing cache. Same never-raises contract as
    get_price_history."""

    def fetch():
        df = _retry(lambda: yf.Ticker(ticker).history(period=f"{years}y"))
        if df is None or df.empty:
            raise ValueError(f"empty long price history for {ticker}")
        df = df.dropna(subset=["Close"])
        if df.empty:
            raise ValueError(f"empty long price history for {ticker} after dropping incomplete rows")
        return df.reset_index().to_dict(orient="list")

    try:
        raw, _fresh = cached_fetch("trading_long", f"price_{years}y_{ticker}", ttl_hours, fetch)
        df = pd.DataFrame(raw)
        if "Date" in df.columns:
            df["Date"] = pd.to_datetime(df["Date"], utc=True)
            df = df.set_index("Date")
        return df
    except Exception:
        return None


def get_price_histories_long(
    tickers: list[str], years: int = 10, ttl_hours: float = 720, max_workers: int = 16
) -> dict[str, Optional[pd.DataFrame]]:
    """Batch version of get_price_history_long — see get_price_histories."""
    if not tickers:
        return {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        results = list(executor.map(lambda t: get_price_history_long(t, years, ttl_hours), tickers))
    return dict(zip(tickers, results))


def get_price_histories(
    tickers: list[str], ttl_hours: float = PRICE_TTL_HOURS, max_workers: int = 16, limit: Optional[DownloadLimit] = None
) -> dict[str, Optional[pd.DataFrame]]:
    """Batch version of get_price_history — fetches many tickers concurrently
    (I/O-bound: network + per-ticker cache file, threads release the GIL
    while waiting on either) instead of one at a time. A full ~500-ticker
    scan is network-latency-bound, so this is the single biggest lever on
    cold-cache scan time; each ticker still goes through the same cache/
    retry/degrade path as get_price_history, so results are identical —
    just fetched in parallel. `limit` (default: none) ends the batch early
    when the source stops answering."""
    if not tickers:
        return {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        results = list(executor.map(lambda t: get_price_history(t, ttl_hours, limit), tickers))
    return dict(zip(tickers, results))


def _usable_info(info) -> bool:
    """yfinance answers a blocked or rate-limited request with a stub such as
    {'trailingPegRatio': None} instead of raising; a real profile names the
    security."""
    return isinstance(info, dict) and any(info.get(k) for k in ("symbol", "quoteType", "shortName", "longName"))


def get_info(ticker: str, ttl_hours: float = 168) -> Optional[dict]:
    """Company profile / snapshot fundamentals (sector, industry, margins,
    market cap, etc). Returns None on failure. A stub answer is a failure: it
    is never cached, and a stub already in the cache is fetched again."""
    ns, key = "value/fundamentals", f"info_{ticker}"
    cached = get_cached(ns, key, ttl_hours)
    if _usable_info(cached):
        return cached
    try:
        info = _retry(lambda: yf.Ticker(ticker).info)
        if not _usable_info(info):
            raise ValueError(f"no usable info for {ticker}")
    except Exception:
        stale = get_cached_even_if_stale(ns, key)
        return stale if _usable_info(stale) else None
    try:
        set_cached(ns, key, info)
    except Exception:
        pass
    return info


def get_financial_statements(ticker: str, ttl_hours: float = 168) -> dict:
    """Returns dict with 'income_stmt', 'balance_sheet', 'cashflow' as
    (possibly empty) records-oriented lists. Missing statements degrade to
    empty lists rather than raising, so downstream ratio functions can check
    length and return None per-metric instead of crashing."""

    def fetch():
        t = yf.Ticker(ticker)
        out = {}
        for attr, key in [
            ("financials", "income_stmt"),
            ("balance_sheet", "balance_sheet"),
            ("cashflow", "cashflow"),
        ]:
            try:
                df = _retry(lambda a=attr: getattr(t, a))
                if df is None or df.empty:
                    out[key] = []
                else:
                    df = df.reset_index()
                    df.columns = [str(c) for c in df.columns]
                    out[key] = df.to_dict(orient="list")
            except Exception:
                out[key] = []
        return out

    try:
        value, _fresh = cached_fetch("value/fundamentals", f"stmts_{ticker}", ttl_hours, fetch)
        return value
    except Exception:
        return {"income_stmt": [], "balance_sheet": [], "cashflow": []}


def get_quarterly_income_statement(ticker: str, ttl_hours: float = 168) -> list:
    """Returns the quarterly income statement as a (possibly empty)
    records-oriented list, distinct from get_financial_statements()'s annual
    'income_stmt' — needed for CANSLIM's "C" (latest-quarter YoY growth),
    which must not be computed from annual data."""

    def fetch():
        t = yf.Ticker(ticker)
        try:
            df = _retry(lambda: t.quarterly_financials)
            if df is None or df.empty:
                return []
            df = df.reset_index()
            df.columns = [str(c) for c in df.columns]
            return df.to_dict(orient="list")
        except Exception:
            return []

    try:
        value, _fresh = cached_fetch("value/fundamentals", f"qstmt_{ticker}", ttl_hours, fetch)
        return value
    except Exception:
        return []


def get_news(ticker: str, ttl_hours: float = 12, limit: int = 8) -> list[dict]:
    """Recent headlines for a ticker via yfinance's free news feed (Yahoo
    Finance) — real catalysts/news, no separate paid API key required.
    Returns [] (never raises) if unavailable."""

    def fetch():
        raw = _retry(lambda: yf.Ticker(ticker).news) or []
        items = []
        for item in raw[:limit]:
            content = item.get("content", item)  # yfinance has changed this shape across versions
            title = content.get("title") or item.get("title")
            if not title:
                continue
            publisher = (content.get("provider") or {}).get("displayName") if isinstance(content.get("provider"), dict) else item.get("publisher")
            link = (content.get("canonicalUrl") or {}).get("url") if isinstance(content.get("canonicalUrl"), dict) else item.get("link")
            pub_date = content.get("pubDate") or item.get("providerPublishTime")
            items.append({"title": title, "publisher": publisher or "unknown", "link": link, "published": pub_date})
        return items

    try:
        value, _fresh = cached_fetch("value/catalysts", f"news_{ticker}", ttl_hours, fetch)
        return value
    except Exception:
        return []


def _with_total_revenue(df: pd.DataFrame) -> pd.DataFrame:
    """Yahoo sometimes drops the "Total Revenue" row of every company (8-17 Dec
    2026 and later): "Operating Revenue" then takes its place. The two are equal
    for most companies, banks and insurers included, but not all (Visa +28%,
    Marriott -73%), so it isn't used if it is too far, in any year, from
    Operating Income + Total Expenses, which equals Total Revenue. Banks and
    insurers lack those rows and aren't checked.

    All years or none: a Total Revenue row with gaps is left as it is, because
    filling single years from the other row would show up as growth that never
    happened."""
    if "Operating Revenue" not in df.index:
        return df
    if "Total Revenue" in df.index and df.loc["Total Revenue"].notna().any():
        return df
    revenue = pd.to_numeric(df.loc["Operating Revenue"])
    if "Operating Income" in df.index and "Total Expenses" in df.index:
        total = pd.to_numeric(df.loc["Operating Income"]) + pd.to_numeric(df.loc["Total Expenses"])
        if ((revenue / total - 1).abs() * 100 > MAX_OPERATING_REVENUE_GAP_PCT).any():
            return df
    df.loc["Total Revenue"] = revenue
    return df


def statement_to_df(records: list) -> pd.DataFrame:
    """Helper: rebuild a DataFrame from the records list produced above,
    indexed by the line-item column (first column from reset_index). Fills in a
    missing "Total Revenue" here, on read, so cached statements get it too."""
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    if df.empty:
        return df
    first_col = df.columns[0]
    return _with_total_revenue(df.set_index(first_col))
