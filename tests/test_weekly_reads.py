import numpy as np
import pandas as pd
import pytest

from src.common.charts import price_chart
from src.market.stage_cycle import classify_stage, price_vs_wma
from src.trading import report
from src.trading import weekly_reads as wr


def _weekly(closes, start="2024-01-05"):
    idx = pd.date_range(start, periods=len(closes), freq="W-FRI", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1_000_000.0}, index=idx)


# ---------------------------------------------------------------- stage

@pytest.mark.parametrize("above,slope,last_sloped,expected", [
    (True, "up", "up", 2),
    (False, "down", "down", 4),
    (True, "down", "down", 1),
    (False, "up", "up", 3),
    (True, "flat", "down", 1),
    (False, "flat", "down", 1),
    (True, "flat", "up", 3),
    (False, "flat", "up", 3),
    (True, "flat", None, None),
    (False, "flat", None, None),
])
def test_classify_stage_every_combination(above, slope, last_sloped, expected):
    assert classify_stage({"above": above, "slope": slope, "last_sloped": last_sloped}) == expected


def test_stage_none_without_enough_bars():
    assert classify_stage(price_vs_wma(_weekly([100] * 20), 30)) is None


def test_stage_from_prices():
    up, down = list(np.linspace(100, 200, 60)), list(np.linspace(200, 100, 60))
    stage = lambda closes: classify_stage(price_vs_wma(_weekly(closes), 30))
    assert stage(up) == 2
    assert stage(down) == 4
    assert stage(up + [178]) == 3    # pullback below a still-rising WMA
    assert stage(down + [122]) == 1  # pop above a still-falling WMA
    assert stage(up + [150]) == 4    # deep enough to turn the WMA itself down
    assert stage([100] * 60) is None  # never sloped


def test_last_sloped_skips_trailing_flat_weeks():
    r = price_vs_wma(_weekly(list(np.linspace(200, 100, 60)) + [100] * 40), 30)
    assert r["slope"] == "flat"
    assert r["last_sloped"] == "down"


# ------------------------------------------------------------- Mansfield RS

def test_mansfield_value_matches_formula():
    stock, bench = _weekly(np.linspace(100, 180, 70)), _weekly(np.linspace(400, 440, 70))
    r = wr.mansfield_rs(stock, bench)
    rp = np.linspace(100, 180, 70) / np.linspace(400, 440, 70)
    assert r["value"] == pytest.approx((rp[-1] / rp[-52:].mean() - 1) * 100)
    prior = rp[-5] / rp[-56:-4].mean() - 1
    assert r["side"] == "positive"
    assert r["direction"] == ("up" if r["value"] > prior * 100 else "down")


def test_mansfield_negative_and_sign_independent_of_direction():
    bench = _weekly([100] * 70)
    assert wr.mansfield_rs(_weekly(np.linspace(200, 100, 70)), bench)["side"] == "negative"
    recovering = wr.mansfield_rs(_weekly(list(np.linspace(200, 100, 65)) + [104, 108, 112, 116, 120]), bench)
    assert (recovering["side"], recovering["direction"]) == ("negative", "up")
    fading = wr.mansfield_rs(_weekly(list(np.linspace(100, 200, 65)) + [196, 192, 188, 184, 180]), bench)
    assert (fading["side"], fading["direction"]) == ("positive", "down")


def test_mansfield_against_itself_is_zero_and_flat():
    b = _weekly(np.linspace(100, 180, 70))
    r = wr.mansfield_rs(b, b)
    assert (r["value"], r["side"], r["direction"]) == (0.0, "zero", "flat")


def test_mansfield_short_history():
    bench = _weekly([100] * 70)
    assert wr.mansfield_rs(_weekly(range(100, 151)), _weekly([100] * 51)) is None
    r = wr.mansfield_rs(_weekly(range(100, 152)), _weekly([100] * 52))
    assert r["value"] > 0 and r["direction"] is None  # a value, but no 4-weeks-ago to compare with
    assert wr.mansfield_rs(None, bench) is None
    assert wr.mansfield_rs(bench, None) is None


def test_mansfield_misaligned_dates_use_shared_weeks_only():
    stock_px, bench_px = np.linspace(100, 180, 80), np.linspace(400, 440, 80)
    stock, bench = _weekly(stock_px), _weekly(bench_px)
    r = wr.mansfield_rs(stock.drop(stock.index[70]), bench.iloc[5:78])
    keep = [i for i in range(5, 78) if i != 70]
    rp = stock_px[keep] / bench_px[keep]
    assert r["value"] == pytest.approx((rp[-1] / rp[-52:].mean() - 1) * 100)
    assert r["bar_date"] == stock.index[77]
    assert wr.mansfield_rs(stock.iloc[:40], bench.iloc[40:]) is None


# -------------------------------------------------------- support/resistance

def test_levels_are_most_recent_confirmed_swings():
    # highs 120 (wk 10) and 130 (wk 20); lows 100 (wk 15) and 110 (wk 25); now 118
    px = np.r_[np.linspace(90, 120, 11), np.linspace(120, 100, 6)[1:], np.linspace(100, 130, 6)[1:],
               np.linspace(130, 110, 6)[1:], [114, 120, 118]]
    df = _weekly(px)
    r = wr.support_resistance(df)
    assert (r["support"]["price"], r["support"]["date"]) == (110, df.index[25])
    assert (r["resistance"]["price"], r["resistance"]["date"]) == (130, df.index[20])
    assert r["support"]["distance_pct"] == pytest.approx((110 / 118 - 1) * 100)
    assert r["resistance"]["distance_pct"] == pytest.approx((130 / 118 - 1) * 100)


def test_broken_swing_low_is_skipped_for_an_older_lower_one():
    px = np.r_[np.linspace(70, 100, 11), np.linspace(100, 80, 6)[1:], np.linspace(80, 120, 6)[1:],
               np.linspace(120, 105, 6)[1:], np.linspace(105, 118, 4)[1:], [100, 95]]
    r = wr.support_resistance(_weekly(px))
    assert r["support"]["price"] == 80       # 105 is more recent but now above price
    assert r["resistance"]["price"] == 118


def test_no_levels_in_a_straight_line_either_way():
    up = wr.support_resistance(_weekly(np.linspace(100, 200, 40)))
    assert up["support"] is None and up["resistance"] is None
    assert up["period_high"]["is_latest_bar"] is True
    down = wr.support_resistance(_weekly(np.linspace(200, 100, 40)))
    assert down["support"] is None
    assert down["resistance"] is None        # the very first bar is not a known swing high
    assert down["period_low"]["is_latest_bar"] is True


def test_unconfirmed_last_swing_is_not_a_level():
    base = np.linspace(100, 150, 30)
    r = wr.support_resistance(_weekly(np.r_[base, [145, 142]]))   # 5.3% off the high: not confirmed
    assert r["resistance"] is None
    assert r["period_high"]["price"] == 150 and r["period_high"]["is_latest_bar"] is False
    r = wr.support_resistance(_weekly(np.r_[base, [145, 137]]))   # 8.7% off: confirmed
    assert r["resistance"]["price"] == 150
    assert r["support"] is None              # the running low has not bounced yet


def test_levels_none_on_short_or_missing_history():
    assert wr.support_resistance(None) is None
    assert wr.support_resistance(_weekly([100] * 10)) is None


# ------------------------------------------------------- scan/chart plumbing

CFG = {"trading": {"weekly": {}}}


def _patch_prices(monkeypatch, benchmark):
    idx = pd.bdate_range("2024-01-01", periods=500, tz="UTC")
    c = pd.Series(np.linspace(100, 200, 500), index=idx)
    daily = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1e6})
    calls = []

    def fake_history(ticker, *a, **k):
        calls.append(ticker)
        return daily if benchmark else None

    monkeypatch.setattr(report, "get_price_histories", lambda tickers, **k: {t: daily for t in tickers if t != "BAD"})
    monkeypatch.setattr(report, "get_price_history", fake_history)
    monkeypatch.setattr(report, "evaluate_market_health", lambda *a, **k: {"match_pct": 0.0})
    monkeypatch.setattr(report, "_rs_ratings_for", lambda tickers, *a: {t: 90.0 for t in tickers})
    return calls


def test_weekly_scan_survives_benchmark_failure_and_missing_ticker(monkeypatch):
    calls = _patch_prices(monkeypatch, benchmark=False)
    out = report.scan_universe(["AAA", "BBB", "BAD"], CFG, "week").set_index("ticker")
    assert calls == ["SPY"]  # once per scan, not per ticker
    assert out.loc["AAA", "stage"] == 2
    assert pd.isna(out.loc["AAA", "mansfield_rs"])
    assert pd.isna(out.loc["BAD", "stage"])


def test_day_scan_schema_has_no_weekly_read_columns(monkeypatch):
    _patch_prices(monkeypatch, benchmark=True)
    day = report.scan_universe(["AAA"], CFG)
    week = report.scan_universe(["AAA"], CFG, "week")
    added = set(week.columns) - set(day.columns)
    from src.trading.failure import failure_columns
    assert added == ({"vdu_week", "rsi_week", "rsi_day"} | set(wr.scan_columns({"trend": None, "stage": None, "mansfield": None, "levels": None}))
                     | set(failure_columns(None, None, False)))


def test_chart_gets_rs_panel_only_when_reads_are_passed():
    df = _weekly(np.linspace(100, 200, 80))
    plain = price_chart(df, "X")
    assert "yaxis3" not in plain.layout.to_plotly_json()
    reads = wr.weekly_reads(df, _weekly([100] * 80), {})
    full = price_chart(df, "X", weekly_reads=reads)
    assert "yaxis3" in full.layout.to_plotly_json()
    assert {"WMA30", "Mansfield RS"} <= {t.name for t in full.data}
