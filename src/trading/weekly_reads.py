"""
Weekly reads for the Trading Scanner: market-cycle stage (30-week WMA),
Mansfield relative strength, and the latest support/resistance. This module
only computes them; screen_tables.py decides what is filtered on.

Pure functions on weekly bars (data -> dict | None); None means "couldn't be
evaluated". The WMA30/slope math is src/market/stage_cycle.py's, so the stage
read agrees with Market Pulse and Sector Screening.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from src.market.stage_cycle import classify_stage, price_vs_wma
from src.trading import indicators as ind

MIN_LEVEL_BARS = 20


def mansfield_rs(
    weekly: Optional[pd.DataFrame], benchmark_weekly: Optional[pd.DataFrame],
    window: int = 52, direction_weeks: int = 4,
) -> Optional[dict]:
    """MRS = (RP / SMA(RP, window) - 1) * 100, with RP = close / benchmark
    close on the weeks both series have. `direction` compares the latest value
    with `direction_weeks` earlier; None if there isn't enough history for it."""
    if weekly is None or benchmark_weekly is None or weekly.empty or benchmark_weekly.empty:
        return None
    merged = pd.concat([weekly["Close"], benchmark_weekly["Close"]], axis=1, join="inner").astype(float)
    merged.columns = ["stock", "bench"]
    merged = merged[merged["bench"] > 0].dropna()
    if len(merged) < window:
        return None
    rp = merged["stock"] / merged["bench"]
    series = ((rp / rp.rolling(window).mean() - 1) * 100).replace([np.inf, -np.inf], np.nan).dropna()
    if series.empty:
        return None
    value = float(series.iloc[-1])
    direction = None
    if len(series) > direction_weeks:
        prior = float(series.iloc[-1 - direction_weeks])
        direction = "up" if value > prior else ("down" if value < prior else "flat")
    return {
        "value": value,
        "side": "positive" if value > 0 else ("negative" if value < 0 else "zero"),
        "direction": direction,
        "direction_weeks": direction_weeks,
        "series": series,
        "bar_date": series.index[-1],
    }


def support_resistance(weekly: Optional[pd.DataFrame], zigzag_pct_threshold: float = 8.0) -> Optional[dict]:
    """Support = most recent confirmed swing low below the latest close;
    resistance = most recent confirmed swing high above it; each is None when
    no such swing exists.

    ind.find_swings only returns extremes that price has already reversed from
    by `zigzag_pct_threshold`%, so the still-running last extreme is never
    included. It can return the very first bar as a "high" though — nothing
    before that bar is known, so that one is dropped."""
    if weekly is None or len(weekly) < MIN_LEVEL_BARS:
        return None
    price = float(weekly["Close"].iloc[-1])
    if not price > 0:
        return None
    swings = [s for s in ind.find_swings(weekly, zigzag_pct_threshold) if s["idx"] > 0]

    def level(date, level_price: float) -> dict:
        return {"price": float(level_price), "date": date, "distance_pct": (float(level_price) / price - 1) * 100}

    def latest_swing(kind: str, beyond) -> Optional[dict]:
        for s in reversed(swings):
            if s["type"] == kind and beyond(s["price"]):
                return level(s["date"], s["price"])
        return None

    high_date, low_date = weekly["High"].idxmax(), weekly["Low"].idxmin()
    return {
        "support": latest_swing("low", lambda p: p < price),
        "resistance": latest_swing("high", lambda p: p > price),
        # plain facts for the "none found" copy, not levels
        "period_high": {**level(high_date, weekly["High"].max()), "is_latest_bar": high_date == weekly.index[-1]},
        "period_low": {**level(low_date, weekly["Low"].min()), "is_latest_bar": low_date == weekly.index[-1]},
        "zigzag_pct_threshold": zigzag_pct_threshold,
    }


def weekly_reads(weekly: Optional[pd.DataFrame], benchmark_weekly: Optional[pd.DataFrame], cfg: dict) -> dict:
    """All three reads for one ticker. `cfg` = the full config.yaml dict."""
    sc = cfg.get("stage_cycle", {})
    weekly_cfg = cfg.get("trading", {}).get("weekly", {})
    mrs_cfg, sr_cfg = weekly_cfg.get("mansfield_rs", {}), weekly_cfg.get("support_resistance", {})
    trend = price_vs_wma(weekly, int(sc.get("wma_weeks", 30)), float(sc.get("slope_flat_pct", 0.1)))
    return {
        "trend": trend,
        "stage": classify_stage(trend),
        "mansfield": mansfield_rs(
            weekly, benchmark_weekly, int(mrs_cfg.get("window_weeks", 52)), int(mrs_cfg.get("direction_weeks", 4))),
        "levels": support_resistance(weekly, float(sr_cfg.get("zigzag_pct_threshold", 8.0))),
    }


def scan_columns(reads: dict) -> dict:
    """Flat scalars for one scan-table row."""
    trend, mrs, levels = reads["trend"] or {}, reads["mansfield"] or {}, reads["levels"] or {}
    support, resistance = levels.get("support") or {}, levels.get("resistance") or {}
    return {
        "stage": reads["stage"],
        "vs_wma30_pct": trend.get("distance_pct"),
        "wma30_slope": trend.get("slope"),
        "wma30_slope_weeks": trend.get("slope_weeks"),
        "mansfield_rs": mrs.get("value"),
        "mansfield_direction": mrs.get("direction"),
        # benchmark data ends before the stock's own latest week
        "mansfield_stale": bool(mrs and trend and mrs["bar_date"] < trend["bar_date"]),
        "levels_evaluated": bool(levels),  # tells "no level found" apart from "not enough data"
        "support_price": support.get("price"),
        "support_pct": support.get("distance_pct"),
        "resistance_price": resistance.get("price"),
        "resistance_pct": resistance.get("distance_pct"),
    }
