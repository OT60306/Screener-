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
from src.common.market_index import get_sp500_tickers
from src.trading import indicators as ind


# ---------------------------------------------------------------- pure math

def wma(series: pd.Series, window: int) -> pd.Series:
    """Linearly weighted MA: newest bar weight = window, oldest = 1."""
    weights = np.arange(1, window + 1, dtype=float)
    return series.rolling(window).apply(lambda x: np.dot(x, weights) / weights.sum(), raw=True)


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
    return {
        "price": price,
        "wma": wma_now,
        "above": price > wma_now,
        "distance_pct": (price / wma_now - 1) * 100,
        "weeks_on_side": _run_length(above),
        "slope": direction.iloc[-1],
        "slope_change_pct": float(chg_pct.iloc[-1]),
        "slope_weeks": _run_length(direction),
        "wma_series": w,
        "bar_date": weekly.index[-1],
    }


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
    weeks_on_side = _run_length(mi_weekly > 0)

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

def _fetch_net_advances(ttl_hours: float) -> tuple[Optional[pd.Series], bool, int]:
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
        na = net_advances(closes)
        return {
            "dates": [d.isoformat() for d in na.index],
            "values": [int(v) for v in na.values],
            "n_tickers": int(closes.shape[1]),
        }

    try:
        raw, fresh = cached_fetch("market", "sp500_net_advances", ttl_hours, fetch)
        idx = pd.to_datetime(raw["dates"], utc=True)
        return pd.Series(raw["values"], index=idx, dtype=float), fresh, raw.get("n_tickers", 0)
    except Exception:
        return None, False, 0


def build_stage_cycle(cfg: dict, ticker: str) -> dict:
    """Never raises — each half reports its own error so one failing source
    doesn't blank the other."""
    sc = cfg.get("stage_cycle", {})
    window = int(sc.get("wma_weeks", 30))
    out: dict = {"ticker": ticker}

    daily = get_price_history(ticker, ttl_hours=float(sc.get("price_ttl_hours", 0.25)))
    weekly = ind.resample_weekly(daily)
    out["trend"] = price_vs_wma(weekly, window, float(sc.get("slope_flat_pct", 0.1)))
    out["weekly"] = weekly

    net_adv, fresh, n = _fetch_net_advances(float(sc.get("breadth_ttl_hours", 0.5)))
    lookback = int(sc.get("ad_lookback_weeks", 52))
    out["breadth"] = breadth_read(net_adv, int(sc.get("momentum_days", 200)), lookback)
    out["breadth_fresh"] = fresh
    out["breadth_n"] = n
    out["divergence"] = (
        ad_divergence(weekly["Close"], out["breadth"]["ad_line_weekly"])
        if out["breadth"] and weekly is not None else None
    )
    return out
