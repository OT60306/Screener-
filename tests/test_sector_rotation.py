import numpy as np
import pandas as pd

from src.market import sector_rotation as sr


def _weekly(closes, start="2024-01-05"):
    idx = pd.date_range(start, periods=len(closes), freq="W-FRI", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1000.0}, index=idx)


def _daily(closes, highs=None, lows=None, vol=1000.0):
    idx = pd.bdate_range("2024-01-01", periods=len(closes), tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": highs if highs is not None else c * 1.01,
                         "Low": lows if lows is not None else c * 0.99, "Close": c, "Volume": vol}, index=idx)


def test_quadrant_boundaries():
    assert sr.quadrant(101, 101) == "Leading"
    assert sr.quadrant(101, 99) == "Weakening"
    assert sr.quadrant(99, 99) == "Lagging"
    assert sr.quadrant(99, 101) == "Improving"


def test_rrg_outperformer_is_leading():
    bench = _weekly([100.0] * 60)
    etf = _weekly(100 * 1.01 ** np.arange(60))  # +1%/wk vs a flat benchmark: steady outperformance
    last = sr.rrg_series(etf, bench, 26, 4).iloc[-1]
    assert last["rs_ratio"] > 100
    assert abs(last["rs_momentum"] - 100) < 1e-9  # a steady lead neither gains nor fades
    accelerating = _weekly(100 * np.cumprod(1 + np.linspace(0, 0.03, 60)))
    last = sr.rrg_series(accelerating, bench, 26, 4).iloc[-1]
    assert sr.quadrant(last["rs_ratio"], last["rs_momentum"]) == "Leading"


def test_rrg_underperformer_is_left_of_center():
    bench = _weekly([100.0] * 60)
    etf = _weekly(100 * 0.99 ** np.arange(60))
    last = sr.rrg_series(etf, bench, 26, 4).iloc[-1]
    assert last["rs_ratio"] < 100


def test_rrg_turning_up_after_decline_is_improving():
    bench = _weekly([100.0] * 60)
    closes = list(100 * 0.98 ** np.arange(50)) + list(100 * 0.98 ** 49 * 1.03 ** np.arange(1, 11))
    last = sr.rrg_series(_weekly(closes), bench, 26, 4).iloc[-1]
    assert last["rs_momentum"] > 100


def test_rrg_none_on_short_or_missing_history():
    assert sr.rrg_series(_weekly([100.0] * 20), _weekly([100.0] * 20), 26, 4) is None
    assert sr.rrg_series(None, _weekly([100.0] * 60)) is None
    assert sr.rrg_series(_weekly([100.0] * 60), None) is None


def test_rrg_uses_only_shared_weeks():
    bench = _weekly([100.0] * 60, start="2024-01-05")
    etf = _weekly([100.0] * 60, start="2024-03-01")  # 8 weeks later
    rrg = sr.rrg_series(etf, bench, 26, 4)
    assert rrg.index.min() >= etf.index.min()


def test_relative_performance_is_return_difference():
    bench = _weekly([100.0] * 10 + [110.0])  # +10% over the last week
    etf = _weekly([100.0] * 10 + [105.0])    # +5%
    perf = sr.relative_performance(etf, bench, {"1W": 1, "1Y": 52})
    assert abs(perf["1W"] - (-5.0)) < 1e-9
    assert perf["1Y"] is None  # not enough history


def test_day_change_vs():
    bench = _daily([100.0, 101.0])
    etf = _daily([50.0, 51.0])
    assert abs(sr.day_change_vs(etf, bench) - 1.0) < 1e-9  # +2% vs +1%
    assert sr.day_change_vs(None, bench) is None


def test_cmf_sign_and_range():
    n = 25
    c = pd.Series(np.full(n, 100.0))
    closes_at_high = _daily(c.values, highs=c.values, lows=c.values - 2)
    closes_at_low = _daily(c.values, highs=c.values + 2, lows=c.values)
    assert sr.chaikin_money_flow(closes_at_high, 20) == 1.0
    assert sr.chaikin_money_flow(closes_at_low, 20) == -1.0
    assert sr.chaikin_money_flow(_daily(c.values[:10]), 20) is None


def test_cmf_no_range_days_count_as_zero_and_no_volume_is_none():
    c = np.full(20, 100.0)
    assert sr.chaikin_money_flow(_daily(c, highs=c, lows=c), 20) == 0.0
    assert sr.chaikin_money_flow(_daily(c, vol=0.0), 20) is None


def test_flow_read():
    assert sr.flow_read("Improving", True, 0.1) == "Inflow"
    assert sr.flow_read("Leading", True, None) == "Inflow"
    assert sr.flow_read("Leading", True, -0.2) == "Mixed"
    assert sr.flow_read("Lagging", False, -0.1) == "Outflow"
    assert sr.flow_read("Weakening", True, -0.1) == "Mixed"
    assert sr.flow_read(None, None, None) == "Mixed"


def test_sector_rotation_rows_end_to_end_and_missing_benchmark():
    days = 520
    bench_d = _daily(np.full(days, 100.0))
    up = _daily(100 * 1.001 ** np.arange(days))
    rows = [{"sector": "Tech", "ticker": "XLK", "daily": up, "weekly": None, "trend": None}]
    from src.trading.indicators import resample_weekly
    rows[0]["weekly"] = resample_weekly(up)
    cfg = {"stage_cycle": {"rotation": {"performance_weeks": {"1W": 1, "1M": 4}}}}

    out = sr.sector_rotation_rows(rows, bench_d, cfg)[0]
    assert out["etf"] == "XLK"
    assert out["quadrant"] in sr.QUADRANTS
    assert out["mansfield"] > 0
    assert out["performance"]["1M"] > 0
    assert out["rrg_tail"] is not None and len(out["rrg_tail"]) <= 8

    no_bench = sr.sector_rotation_rows(rows, None, cfg)[0]
    assert no_bench["quadrant"] is None and no_bench["mansfield"] is None
    assert no_bench["performance"] == {"1W": None, "1M": None}
    assert no_bench["cmf"] is not None
    assert no_bench["flow"] == "Mixed"
