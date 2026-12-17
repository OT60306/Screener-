import numpy as np
import pandas as pd

from src.market import stage_cycle as sc


def _weekly(closes):
    idx = pd.date_range("2024-01-05", periods=len(closes), freq="W-FRI", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1}, index=idx)


def test_wma_weights_newest_most():
    s = pd.Series([1.0, 2.0, 3.0])
    # (1*1 + 2*2 + 3*3) / 6
    assert sc.wma(s, 3).iloc[-1] == 14 / 6


def test_price_vs_wma_none_on_short_history():
    assert sc.price_vs_wma(_weekly([100] * 20), 30) is None


def test_price_vs_wma_uptrend_above_and_rising():
    r = sc.price_vs_wma(_weekly(np.linspace(100, 200, 60)), 30)
    assert r["above"] is True
    assert r["distance_pct"] > 0
    assert r["slope"] == "up"
    assert r["slope_weeks"] >= 29


def test_price_vs_wma_downtrend_below_and_falling():
    r = sc.price_vs_wma(_weekly(np.linspace(200, 100, 60)), 30)
    assert r["above"] is False
    assert r["slope"] == "down"
    assert r["weeks_on_side"] >= 29


def test_net_advances_counts_and_ignores_nan():
    closes = pd.DataFrame({"A": [1, 2, 3], "B": [5, 4, 4], "C": [np.nan, 1, 0]})
    na = sc.net_advances(closes)
    assert list(na) == [1 - 1, 1 - 1]  # day1: A up, B down, C NaN; day2: A up, B flat, C down


def test_breadth_read_momentum_sign_and_duration():
    idx = pd.bdate_range("2024-01-01", periods=400, tz="UTC")
    vals = np.r_[np.full(300, 50.0), np.full(100, -200.0)]
    r = sc.breadth_read(pd.Series(vals, index=idx), momentum_days=200)
    assert r["mi_above_zero"] is False
    assert 0 < r["mi_days_on_side"] < 100
    assert r["ad_rising_10w"] is False


def test_breadth_read_none_on_short_history():
    idx = pd.bdate_range("2024-01-01", periods=100, tz="UTC")
    assert sc.breadth_read(pd.Series(1.0, index=idx), momentum_days=200) is None


def test_breadth_read_weeks_match_since_and_capped_flag():
    idx = pd.bdate_range("2024-01-01", periods=400, tz="UTC")
    r = sc.breadth_read(pd.Series(10.0, index=idx), momentum_days=200)
    assert r["mi_above_zero"] is True
    assert r["mi_since_capped"] is True          # never crossed within the history
    vals = np.r_[np.full(300, 50.0), np.full(100, -200.0)]
    r2 = sc.breadth_read(pd.Series(vals, index=idx), momentum_days=200)
    assert r2["mi_since_capped"] is False
    spanned = pd.Series(1, index=idx[idx >= r2["mi_since"]]).resample("W-FRI").last().dropna().shape[0]
    assert r2["mi_weeks_on_side"] == spanned
