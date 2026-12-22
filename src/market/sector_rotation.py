"""
Sector rotation reads for Sector Screening: where money is rotating to,
which sectors are strong or weak, and which stage each one is in.

All reads compare each sector's SPDR ETF with a benchmark (SPY):
- Rotation map (RRG-style): RS-Ratio = trend of relative strength,
  RS-Momentum = whether that trend is speeding up. Quadrants: Leading,
  Weakening, Lagging, Improving. Sectors normally rotate clockwise.
- Relative performance over several windows (sector return - SPY return).
- Chaikin Money Flow (20 days) on the ETF: buying vs selling pressure from
  where each day closes in its range, weighted by volume. A proxy only; real
  ETF fund-flow data is not freely available.

Pure functions (data -> value | None); None = couldn't be evaluated.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

QUADRANTS = ("Leading", "Weakening", "Lagging", "Improving")


def _aligned_ratio(weekly: Optional[pd.DataFrame], bench_weekly: Optional[pd.DataFrame]) -> Optional[pd.Series]:
    if weekly is None or bench_weekly is None or weekly.empty or bench_weekly.empty:
        return None
    merged = pd.concat([weekly["Close"], bench_weekly["Close"]], axis=1, join="inner").astype(float).dropna()
    merged.columns = ["etf", "bench"]
    merged = merged[(merged["bench"] > 0) & (merged["etf"] > 0)]
    return None if merged.empty else merged["etf"] / merged["bench"]


def rrg_series(weekly: Optional[pd.DataFrame], bench_weekly: Optional[pd.DataFrame],
               ratio_weeks: int = 26, momentum_weeks: int = 4, smooth_weeks: int = 1) -> Optional[pd.DataFrame]:
    """Weekly RS-Ratio and RS-Momentum, both centred on 100.
    RS = ETF / benchmark, smoothed by an EMA of `smooth_weeks` (1 = none) so the
    trail shows the trend rather than week-to-week noise. RS-Ratio = 100 * RS / SMA(RS, ratio_weeks): above 100
    = outperforming its own recent average. RS-Momentum = 100 * RS-Ratio /
    RS-Ratio `momentum_weeks` ago: above 100 = relative strength improving."""
    rs = _aligned_ratio(weekly, bench_weekly)
    if rs is None or len(rs) < ratio_weeks + momentum_weeks + 1:
        return None
    if smooth_weeks > 1:
        rs = rs.ewm(span=smooth_weeks, adjust=False).mean()
    ratio = 100 * rs / rs.rolling(ratio_weeks).mean()
    momentum = 100 * ratio / ratio.shift(momentum_weeks)
    out = pd.DataFrame({"rs_ratio": ratio, "rs_momentum": momentum}).dropna()
    return None if out.empty else out


def quadrant(rs_ratio: float, rs_momentum: float) -> str:
    if rs_ratio >= 100:
        return "Leading" if rs_momentum >= 100 else "Weakening"
    return "Improving" if rs_momentum >= 100 else "Lagging"


def relative_performance(weekly: Optional[pd.DataFrame], bench_weekly: Optional[pd.DataFrame],
                         periods: dict[str, int]) -> dict[str, Optional[float]]:
    """{label: ETF % return - benchmark % return} over the last N weekly bars
    (the latest bar may be the still-open week). None where history is short."""
    out: dict[str, Optional[float]] = {label: None for label in periods}
    if weekly is None or bench_weekly is None:
        return out
    merged = pd.concat([weekly["Close"], bench_weekly["Close"]], axis=1, join="inner").astype(float).dropna()
    for label, n in periods.items():
        if len(merged) > n and (merged.iloc[-1 - n] > 0).all():
            ret = merged.iloc[-1] / merged.iloc[-1 - n] - 1
            out[label] = float((ret.iloc[0] - ret.iloc[1]) * 100)
    return out


def day_change_vs(daily: Optional[pd.DataFrame], bench_daily: Optional[pd.DataFrame]) -> Optional[float]:
    """Latest daily bar's % change minus the benchmark's, on their shared dates."""
    if daily is None or bench_daily is None:
        return None
    merged = pd.concat([daily["Close"], bench_daily["Close"]], axis=1, join="inner").astype(float).dropna()
    if len(merged) < 2 or not (merged.iloc[-2] > 0).all():
        return None
    ret = merged.iloc[-1] / merged.iloc[-2] - 1
    return float((ret.iloc[0] - ret.iloc[1]) * 100)


def chaikin_money_flow(daily: Optional[pd.DataFrame], window: int = 20) -> Optional[float]:
    """CMF = sum(money-flow volume) / sum(volume) over `window` days, -1..+1.
    Money-flow multiplier = ((C - L) - (H - C)) / (H - L); 0 on a no-range day."""
    if daily is None or len(daily) < window:
        return None
    d = daily.tail(window).astype(float)
    rng = d["High"] - d["Low"]
    mult = ((d["Close"] - d["Low"]) - (d["High"] - d["Close"])) / rng.where(rng > 0)
    vol = d["Volume"]
    if not vol.sum() > 0:
        return None
    return float((mult.fillna(0) * vol).sum() / vol.sum())


def flow_read(quad: Optional[str], momentum_rising: Optional[bool], cmf: Optional[float]) -> Optional[str]:
    """Plain-language verdict used in the summary: Inflow / Outflow / Mixed, or
    None when the rotation map couldn't be computed (not the same as Mixed).
    A missing CMF doesn't block a verdict; the page labels those "(no CMF)"."""
    if quad is None:
        return None
    rotating_in = quad in ("Improving", "Leading") and momentum_rising
    rotating_out = quad in ("Weakening", "Lagging") and momentum_rising is False
    if rotating_in and (cmf is None or cmf > 0):
        return "Inflow"
    if rotating_out and (cmf is None or cmf < 0):
        return "Outflow"
    return "Mixed"


def _last_date(df: Optional[pd.DataFrame]):
    return None if df is None or df.empty else df.index[-1]


def sector_rotation_rows(rows: list[dict], bench_daily: Optional[pd.DataFrame], cfg: dict) -> list[dict]:
    """One dict per sector for the rotation charts. `rows` = build_sector_cycles()
    ["sectors"] (each has daily/weekly/trend). `cfg` = the full config.yaml dict.
    Fields a sector can't compute are None; a missing benchmark leaves every
    relative read None but keeps stage and CMF."""
    from src.market.stage_cycle import classify_stage
    from src.trading.indicators import resample_weekly
    from src.trading.weekly_reads import mansfield_rs

    sc = cfg.get("stage_cycle", {})
    rc = sc.get("rotation", {})
    mrs_cfg = cfg.get("trading", {}).get("weekly", {}).get("mansfield_rs", {})
    periods = {str(k): int(v) for k, v in rc.get("performance_weeks", {"1W": 1, "1M": 4, "3M": 13, "6M": 26}).items()}
    tail = int(rc.get("tail_weeks", 5))
    bench_weekly = resample_weekly(bench_daily) if bench_daily is not None else None

    out = []
    for r in rows:
        weekly, daily = r.get("weekly"), r.get("daily")
        rrg = rrg_series(weekly, bench_weekly, int(rc.get("ratio_weeks", 26)), int(rc.get("momentum_weeks", 4)),
                         int(rc.get("smooth_weeks", 1)))
        quad = mom_rising = None
        if rrg is not None:
            last = rrg.iloc[-1]
            quad = quadrant(float(last["rs_ratio"]), float(last["rs_momentum"]))
            if len(rrg) > 1:
                mom_rising = bool(last["rs_momentum"] > rrg["rs_momentum"].iloc[-2])
        mrs = mansfield_rs(weekly, bench_weekly, int(mrs_cfg.get("window_weeks", 52)),
                           int(mrs_cfg.get("direction_weeks", 4)))
        cmf = chaikin_money_flow(daily, int(rc.get("cmf_days", 20)))
        perf = relative_performance(weekly, bench_weekly, periods)
        out.append({
            "sector": r["sector"],
            "etf": r["ticker"],
            "stage": classify_stage(r.get("trend")),
            "quadrant": quad,
            "rrg_tail": None if rrg is None else rrg.tail(tail),
            "momentum_rising": mom_rising,
            "mansfield": None if mrs is None else mrs["value"],
            "mansfield_direction": None if mrs is None else mrs["direction"],
            "day_vs_bench": day_change_vs(daily, bench_daily),
            "performance": perf,
            "cmf": cmf,
            "flow": flow_read(quad, mom_rising, cmf),
            "as_of": _last_date(weekly),
            # week the relative reads actually end on (ETF and benchmark both have it)
            "relative_as_of": None if rrg is None else rrg.index[-1],
            # benchmark history ends before this ETF's: relative reads are dated
            "benchmark_lags": bool(_last_date(weekly) is not None and _last_date(bench_weekly) is not None
                                   and _last_date(bench_weekly) < _last_date(weekly))
                              or bool(_last_date(daily) is not None and _last_date(bench_daily) is not None
                                      and _last_date(bench_daily) < _last_date(daily)),
        })
    return out
