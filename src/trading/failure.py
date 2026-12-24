"""
"The Failure" page: short-side candidates from the same weekly scan as the
Trading Scanner.

Two tables, both requiring good volume, a price at or above a floor, price
below the 30-week WMA, Mansfield RS below 0 or pointing down, and a
short interest ratio (days to cover) below a ceiling:
1. Stage 4 — price below a falling WMA30 (the breakdown the owner asked for),
   and an RS Rating below a ceiling (30).
2. Stage 3 — price below a flat WMA30: tops that haven't turned down yet
   (watchlist). A WMA30 that has just turned down already reads as Stage 4,
   so table 1's "WMA30 slope" column shows how many weeks ago it turned.
Tickers with no short-interest data are left out.

Pure functions except fetch_short_info(), which never raises.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import numpy as np
import pandas as pd

from src.trading import indicators as ind

DEFAULTS = {
    "min_avg_volume_50d": 1_000_000,  # shares per day, 50-day average
    "min_price": 10.0,
    "max_short_ratio": 4.0,           # days to cover
    "volume_weeks": 10,               # down-week vs up-week volume window
    "stage4_max_rs_rating": 30.0,     # Stage 4 table only: RS Rating must be below this
    # Kept but flagged "suspect": Yahoo sometimes reports implausibly tiny short interest
    "suspect_max_short_ratio": 0.2,       # days to cover below this
    "suspect_max_short_pct_float": 0.5,   # or short % of float below this
}


def _cfg(cfg: Optional[dict]) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("failure", {}))}


def failure_columns(daily: Optional[pd.DataFrame], weekly: Optional[pd.DataFrame], last_bar_open: bool,
                    volume_weeks: int = 10) -> dict:
    """Extra scan-row scalars for the short side (weekly scan only)."""
    out = {"avg_volume_50d": None, "avg_dollar_volume_50d": None, "pct_from_52w_high": None,
           "down_up_volume_ratio": None, "below_40wk_sma": None}
    if daily is not None and len(daily) >= 50:
        d = daily.tail(50)
        out["avg_volume_50d"] = float(d["Volume"].mean())
        out["avg_dollar_volume_50d"] = float((d["Volume"] * d["Close"]).mean())
    if weekly is None or weekly.empty:
        return out
    close = float(weekly["Close"].iloc[-1])
    high_52 = float(weekly["High"].tail(52).max())
    if high_52 > 0:
        out["pct_from_52w_high"] = (close / high_52 - 1) * 100
    if len(weekly) >= 40:
        out["below_40wk_sma"] = bool(close < float(weekly["Close"].tail(40).mean()))
    done = ind.completed_bars(weekly, last_bar_open)
    if len(done) > volume_weeks:
        recent = done.tail(volume_weeks + 1)
        chg = recent["Close"].diff().iloc[1:]
        vol = recent["Volume"].iloc[1:]
        down, up = vol[chg < 0], vol[chg > 0]
        if len(down) and len(up) and up.mean() > 0:
            out["down_up_volume_ratio"] = float(down.mean() / up.mean())
    return out


def parse_short_info(info: Optional[dict], now: Optional[pd.Timestamp] = None) -> dict:
    """Short-interest fields from a yfinance info dict; None where missing."""
    info = info or {}
    now = now if now is not None else pd.Timestamp.now(tz="UTC")

    def num(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None

    def ts(key):
        v = num(key)
        return None if v is None else pd.Timestamp(v, unit="s", tz="UTC")

    ratio = num("shortRatio")
    pct = num("shortPercentOfFloat")
    upcoming = [t for t in (ts("earningsTimestampStart"), ts("earningsTimestamp")) if t is not None and t >= now]
    return {
        "short_ratio": ratio if ratio is not None and ratio > 0 else None,  # Yahoo uses 0 for "no data" too
        "short_pct_float": None if pct is None else pct * 100,
        "short_date": ts("dateShortInterest"),
        "next_earnings": min(upcoming) if upcoming else None,
    }


def _technical_mask(results: pd.DataFrame, cfg: dict) -> pd.Series:
    def col(name):
        return results[name] if name in results.columns else pd.Series(np.nan, index=results.index)

    num = lambda name: pd.to_numeric(col(name), errors="coerce")
    error = col("error").apply(lambda v: isinstance(v, str))
    mrs = num("mansfield_rs")
    weak_rs = (mrs < 0) | (col("mansfield_direction") == "down")
    return (~error & (num("avg_volume_50d") >= cfg["min_avg_volume_50d"]) & (num("last_close") >= cfg["min_price"])
            & (num("vs_wma30_pct") < 0) & mrs.notna() & weak_rs)


def technical_candidates(results: pd.DataFrame, cfg: Optional[dict] = None) -> dict[str, pd.DataFrame]:
    """{"stage4", "stage3"} before the short-interest filter."""
    c = _cfg(cfg)
    if results is None or results.empty:
        cols = list(results.columns) if results is not None else []
        empty = pd.DataFrame(columns=cols if "ticker" in cols else ["ticker", *cols])
        return {"stage4": empty, "stage3": empty}
    base = _technical_mask(results, c)
    stage = pd.to_numeric(results.get("stage"), errors="coerce")
    slope = results.get("wma30_slope")
    rs = pd.to_numeric(results["rs_rating"], errors="coerce") if "rs_rating" in results.columns \
        else pd.Series(np.nan, index=results.index)
    return {
        "stage4": results[base & (stage == 4) & (slope == "down") & (rs < c["stage4_max_rs_rating"])],
        "stage3": results[base & (stage == 3) & (slope == "flat")],
    }


def apply_short_filter(table: pd.DataFrame, short: dict[str, dict], cfg: Optional[dict] = None) -> dict:
    """Joins short data, keeps short_ratio < max; ranks weakest first (RS
    Rating, then Mansfield RS). Rows with implausibly tiny short interest stay
    in but get short_suspect=True. Returns {"table", "no_data", "too_high"}."""
    c = _cfg(cfg)
    if table.empty:
        return {"table": table.assign(short_ratio=pd.Series(dtype=float), short_suspect=pd.Series(dtype=bool)),
                "no_data": [], "too_high": []}
    extra = pd.DataFrame([{"ticker": t, **(short.get(t) or parse_short_info(None))} for t in table["ticker"]])
    merged = table.merge(extra, on="ticker", how="left")
    ratio = pd.to_numeric(merged["short_ratio"], errors="coerce")
    no_data = merged.loc[ratio.isna(), "ticker"].tolist()
    too_high = merged.loc[ratio >= c["max_short_ratio"], "ticker"].tolist()
    pct = pd.to_numeric(merged["short_pct_float"], errors="coerce")
    merged["short_suspect"] = (ratio < c["suspect_max_short_ratio"]) | (pct < c["suspect_max_short_pct_float"])
    kept = merged[ratio < c["max_short_ratio"]].assign(
        _rs=pd.to_numeric(merged["rs_rating"], errors="coerce"),
        _mrs=pd.to_numeric(merged["mansfield_rs"], errors="coerce"),
    ).sort_values(["_rs", "_mrs"], ascending=[True, True], na_position="last", kind="mergesort")
    return {"table": kept.drop(columns=["_rs", "_mrs"]).reset_index(drop=True), "no_data": no_data,
            "too_high": too_high}


def fetch_short_info(tickers: list[str], get_info, max_workers: int = 8,
                     max_failures: int = 10) -> tuple[dict[str, dict], int]:
    """({ticker: parse_short_info(info)}, failed count) via `get_info` (cached,
    returns None on failure). Never raises; a failed ticker gets all-None
    fields. After `max_failures` failures the rest are skipped (counted as
    failed) instead of each waiting out its own retries."""
    import threading

    lock, failed = threading.Lock(), [0]

    def one(t):
        with lock:
            if failed[0] >= max_failures:
                failed[0] += 1
                return parse_short_info(None)
        try:
            info = get_info(t)
        except Exception:
            info = None
        if not info:
            with lock:
                failed[0] += 1
        return parse_short_info(info)

    if not tickers:
        return {}, 0
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        out = dict(zip(tickers, ex.map(one, tickers)))
    return out, failed[0]
