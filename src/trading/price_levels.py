"""
Several support/resistance levels per stock, for the mobile stock page.
Information only: no table or filter uses them. The single level in the scan
tables still comes from weekly_reads.support_resistance.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from src.trading import indicators as ind


def price_levels(
    df: Optional[pd.DataFrame], zigzag_pct: float, merge_pct: float, per_side: int = 3,
    keep: tuple[Optional[float], ...] = (),
) -> Optional[dict]:
    """{"support": [...], "resistance": [...]}, nearest to the latest close
    first; None if there is no usable price. Confirmed swing highs and lows on
    the same side of the close and within `merge_pct`% of the group's first
    price become one level: {"price": their average, "low", "high",
    "distance_pct", "turns": how many swings, "last_date", "main"}.
    `keep` = prices of swings that must be shown whatever their distance; such
    a level uses that exact price and has main=True."""
    if df is None or len(df) < 2:
        return None
    close = float(df["Close"].iloc[-1])
    if not close > 0:
        return None
    # the first bar can come back as a "high" only because nothing before it is known
    swings = [s for s in ind.find_swings(df, zigzag_pct) if s["idx"] > 0]
    kept = {float(p) for p in keep if p is not None}

    def side(points: list[dict], nearest_first) -> list[dict]:
        groups: list[list[dict]] = []
        for s in sorted(points, key=lambda s: s["price"]):
            if groups and s["price"] <= groups[-1][0]["price"] * (1 + merge_pct / 100):
                groups[-1].append(s)
            else:
                groups.append([s])
        levels = []
        for g in groups:
            prices = [float(s["price"]) for s in g]
            main = next((p for p in prices if p in kept), None)
            price = sum(prices) / len(prices) if main is None else main
            levels.append({"price": price, "low": prices[0], "high": prices[-1],
                           "distance_pct": (price / close - 1) * 100, "turns": len(g),
                           "last_date": max(s["date"] for s in g), "main": main is not None})
        levels.sort(key=nearest_first)
        return levels[:per_side] + [lv for lv in levels[per_side:] if lv["main"]]

    return {"support": side([s for s in swings if s["price"] < close], lambda lv: -lv["price"]),
            "resistance": side([s for s in swings if s["price"] > close], lambda lv: lv["price"])}
