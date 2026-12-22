"""
Market Stage Cycle (Stan Weinstein style, weekly timeframe) for Page 1.

Four reads:
1. Index price above/below its 30-week WMA, and % distance from it
2. 30-week WMA slope (up / down / flat) and for how many weeks
3. Advance-Decline line (cumulative daily net advances)
4. Momentum Index (200-day MA of daily net advances): above/below zero and
   since when

Breadth source: there's no free NYSE advance/decline feed (Yahoo's ^ADD /
^NYAD etc. return 404), so breadth is computed in-house from the current
S&P 500 constituents' daily closes. That carries survivorship bias (today's
members only) — fine for reading the current cycle, but older A/D history
reads a little stronger than the real index did.

The compute functions are pure (data -> dict | None); the fetch functions
are cached and never raise, per the project's design rules.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf

from src.common.cache import cached_fetch
from src.common.data_fetch import get_price_history
from src.common.market_index import get_sp500_sector_map, get_sp500_tickers
from src.trading import indicators as ind


# ---------------------------------------------------------------- pure math

def wma(series: pd.Series, window: int) -> pd.Series:
    """Linearly weighted MA: newest bar weight = window, oldest = 1."""
    weights = np.arange(1, window + 1, dtype=float)
    total = weights.sum()
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    for i in range(window - 1, len(values)):
        out[i] = np.dot(values[i - window + 1: i + 1], weights) / total
    return pd.Series(out, index=series.index, name=series.name)


def _run_length(flags: pd.Series) -> int:
    """How many trailing entries share the last entry's value."""
    vals = flags.to_numpy()
    if len(vals) == 0:
        return 0
    last = vals[-1]
    n = 0
    for v in vals[::-1]:
        if v != last:
            break
        n += 1
    return n


def price_vs_wma(weekly: pd.DataFrame, window: int = 30, flat_pct: float = 0.1) -> Optional[dict]:
    """Items 1 + 2. `weekly` = weekly OHLC bars (the last bar may be the
    still-open current week)."""
    if weekly is None or len(weekly) < window + 2:
        return None
    close = weekly["Close"].astype(float)
    w = wma(close, window).dropna()
    if len(w) < 2:
        return None
    price, wma_now = float(close.iloc[-1]), float(w.iloc[-1])
    chg_pct = w.pct_change() * 100
    direction = chg_pct.apply(lambda c: "flat" if abs(c) < flat_pct else ("up" if c > 0 else "down")).iloc[1:]
    above = (close.loc[w.index] > w)
    sloped = direction[direction != "flat"]
    return {
        "price": price,
        "wma": wma_now,
        "above": price > wma_now,
        "distance_pct": (price / wma_now - 1) * 100,
        "weeks_on_side": _run_length(above),
        "slope": direction.iloc[-1],
        "slope_change_pct": float(chg_pct.iloc[-1]),
        "slope_weeks": _run_length(direction),
        "last_sloped": sloped.iloc[-1] if len(sloped) else None,  # latest non-flat slope
        "wma_series": w,
        "bar_date": weekly.index[-1],
    }


STAGE_NAMES = {1: "Basing", 2: "Advancing", 3: "Topping", 4: "Declining"}


def classify_stage(trend: Optional[dict]) -> Optional[int]:
    """Weinstein stage 1-4 from a price_vs_wma() result — a rule-based
    approximation. Above a rising WMA = 2, below a falling WMA = 4; anything
    else goes by the latest non-flat slope: down = 1, up = 3. So a pullback
    below a still-rising WMA reads as 3. None if it can't be evaluated."""
    if not trend:
        return None
    if trend["above"] and trend["slope"] == "up":
        return 2
    if not trend["above"] and trend["slope"] == "down":
        return 4
    return {"down": 1, "up": 3}.get(trend["last_sloped"])


def net_advances(closes: pd.DataFrame) -> pd.Series:
    """Daily (advancers - decliners) across the columns of a close-price
    frame. Unchanged or missing (NaN) names count as neither."""
    diff = closes.diff()
    adv = (diff > 0).sum(axis=1)
    dec = (diff < 0).sum(axis=1)
    return (adv - dec).iloc[1:]


def breadth_read(net_adv: pd.Series, momentum_days: int = 200, lookback_weeks: int = 52) -> Optional[dict]:
    """Items 3 + 4 from a daily net-advances series."""
    if net_adv is None or len(net_adv) < momentum_days + 5:
        return None
    ad_line = net_adv.cumsum()
    mi = net_adv.rolling(momentum_days).mean().dropna()

    ad_weekly_full = ad_line.resample("W-FRI").last().dropna()
    ad_ma_full = ad_weekly_full.rolling(30).mean()
    ad_weekly = ad_weekly_full.tail(lookback_weeks)
    ad_ma = ad_ma_full.tail(lookback_weeks)
    ad_ma_now = None if pd.isna(ad_ma_full.iloc[-1]) else float(ad_ma_full.iloc[-1])
    ad_now = float(ad_weekly.iloc[-1])
    ad_10w = float(ad_weekly.iloc[-11]) if len(ad_weekly) > 10 else None
    ad_hi = float(ad_weekly.max())

    mi_now = float(mi.iloc[-1])
    positive = mi > 0
    days_on_side = _run_length(positive)
    since = mi.index[-days_on_side]
    mi_weekly = mi.resample("W-FRI").last().dropna()
    # weekly bars spanned since the daily crossing — derived from the same
    # crossing date so "since" and "weeks" always agree
    weeks_on_side = int(mi.loc[since:].resample("W-FRI").last().dropna().shape[0])
    # run reaches back to the first computable MI value: the real crossing
    # is older than the fetched history, so the duration is a lower bound
    since_capped = days_on_side >= len(mi)

    return {
        "ad_line_weekly": ad_weekly,
        "ad_ma_weekly": ad_ma,
        "ad_now": ad_now,
        "ad_above_ma30": None if ad_ma_now is None else ad_now > ad_ma_now,
        "ad_change_10w": None if ad_10w is None else ad_now - ad_10w,
        "ad_rising_10w": None if ad_10w is None else ad_now > ad_10w,
        "ad_at_high": ad_now >= ad_hi,
        "ad_off_high": ad_hi - ad_now,
        "mi_now": mi_now,
        "mi_above_zero": mi_now > 0,
        "mi_days_on_side": days_on_side,
        "mi_weeks_on_side": weeks_on_side,
        "mi_since": since,
        "mi_since_capped": since_capped,
        "mi_weekly": mi_weekly.tail(lookback_weeks),
        "last_date": net_adv.index[-1],
    }


def ad_divergence(index_weekly_close: pd.Series, ad_weekly: pd.Series, near_pct: float = 2.0) -> Optional[str]:
    """Weinstein's warning: index at/near its 52-week high while the A/D line
    is not (negative divergence), or the reverse at lows (positive)."""
    if index_weekly_close is None or ad_weekly is None or len(ad_weekly) < 10:
        return None
    idx = index_weekly_close.tail(len(ad_weekly))
    price, hi, lo = float(idx.iloc[-1]), float(idx.max()), float(idx.min())
    ad_now, ad_hi, ad_lo = float(ad_weekly.iloc[-1]), float(ad_weekly.max()), float(ad_weekly.min())
    ad_range = ad_hi - ad_lo or 1.0
    ad_pos = (ad_now - ad_lo) / ad_range  # 0 = at 52w low, 1 = at 52w high
    if price >= hi * (1 - near_pct / 100) and ad_pos < 0.8:
        return "negative"
    if price <= lo * (1 + near_pct / 100) and ad_pos > 0.2:
        return "positive"
    return "none"


# ------------------------------------------------------------- data access

ALL_KEY = "S&P 500"


def _fetch_breadth(ttl_hours: float) -> tuple[dict[str, pd.Series], bool, dict[str, int]]:
    """One download of every S&P 500 member -> daily net advances for the
    whole index (key ALL_KEY) and for each GICS sector. Cached as one blob so
    Market Pulse and Sector Screening share the same ~500-ticker fetch.
    Returns ({}, False, {}) if unavailable."""

    def fetch():
        tickers = get_sp500_tickers()
        data = yf.download(
            tickers, period="2y", interval="1d", auto_adjust=True,
            progress=False, threads=True, group_by="column",
        )
        closes = data["Close"] if isinstance(data.columns, pd.MultiIndex) else data
        closes = closes.dropna(how="all")
        if closes.shape[1] < 100 or len(closes) < 250:
            raise ValueError(f"too little breadth data: {closes.shape}")
        groups = {ALL_KEY: list(closes.columns)}
        for t, sector in get_sp500_sector_map().items():
            if t in closes.columns:
                groups.setdefault(sector, []).append(t)
        out = {"dates": None, "series": {}, "counts": {}}
        for name, cols in groups.items():
            na = net_advances(closes[cols])
            out["dates"] = [d.isoformat() for d in na.index]
            out["series"][name] = [int(v) for v in na.values]
            out["counts"][name] = len(cols)
        return out

    try:
        raw, fresh = cached_fetch("market", "sp500_breadth_by_sector", ttl_hours, fetch)
        idx = pd.to_datetime(raw["dates"], utc=True)
        series = {k: pd.Series(v, index=idx, dtype=float) for k, v in raw["series"].items()}
        return series, fresh, raw.get("counts", {})
    except Exception:
        return {}, False, {}


def _cycle_for(ticker: str, net_adv: Optional[pd.Series], sc: dict) -> dict:
    """The four Market-Pulse reads for one price ticker + one breadth series."""
    window = int(sc.get("wma_weeks", 30))
    daily = get_price_history(ticker, ttl_hours=float(sc.get("price_ttl_hours", 0.25)))
    weekly = ind.resample_weekly(daily)
    trend = price_vs_wma(weekly, window, float(sc.get("slope_flat_pct", 0.1)))
    breadth = breadth_read(net_adv, int(sc.get("momentum_days", 200)), int(sc.get("ad_lookback_weeks", 52)))
    divergence = (
        ad_divergence(weekly["Close"], breadth["ad_line_weekly"])
        if breadth and weekly is not None else None
    )
    return {"ticker": ticker, "daily": daily, "weekly": weekly, "trend": trend, "breadth": breadth,
            "divergence": divergence}


def build_stage_cycle(cfg: dict, ticker: str) -> dict:
    """Market Pulse: the selected index + whole-S&P-500 breadth. Never
    raises — each half reports its own None so one failing source doesn't
    blank the other."""
    sc = cfg.get("stage_cycle", {})
    series, fresh, counts = _fetch_breadth(float(sc.get("breadth_ttl_hours", 0.5)))
    out = _cycle_for(ticker, series.get(ALL_KEY), sc)
    out["breadth_fresh"] = fresh
    out["breadth_n"] = counts.get(ALL_KEY, 0)
    return out


def build_sector_cycles(cfg: dict) -> dict:
    """Sector Screening: the same four reads per GICS sector — price/WMA30
    from the sector's SPDR ETF, breadth from that sector's S&P 500 members.
    Sectors come from config.yaml stage_cycle.sectors (name must match the
    GICS sector name on the S&P 500 constituents table)."""
    sc = cfg.get("stage_cycle", {})
    series, fresh, counts = _fetch_breadth(float(sc.get("breadth_ttl_hours", 0.5)))
    rows = []
    for item in sc.get("sectors", []):
        name, etf = item["name"], item["etf"]
        r = _cycle_for(etf, series.get(name), sc)
        r["sector"] = name
        r["breadth_n"] = counts.get(name, 0)
        rows.append(r)
    bench = str(sc.get("rotation", {}).get("benchmark", "SPY"))
    bench_daily = get_price_history(bench, ttl_hours=float(sc.get("price_ttl_hours", 0.25)))
    return {"sectors": rows, "breadth_fresh": fresh, "benchmark": bench, "benchmark_daily": bench_daily}
