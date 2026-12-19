import numpy as np
import pandas as pd
import pytest

from src.trading import indicators as ind
from src.trading import report
from src.trading.patterns.flat_base import detect_flat_base
from src.trading.screening_stages import stage4_entry_trigger
from src.trading.vcp import vcp_analysis


def _df(closes, volumes=None, highs=None, end="2026-12-18"):
    idx = pd.date_range(end=end, periods=len(closes), freq="W-FRI", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c if highs is None else highs, "Low": c, "Close": c,
                         "Volume": volumes if volumes is not None else 100.0}, index=idx)


def ny(text):
    return pd.Timestamp(text, tz="America/New_York")


# ------------------------------------------------------------- breakout

def _pivot(closes, volumes=None, highs=None):
    return ind.find_pivot_breakout(_df(closes, volumes, highs), base_window=7, ema_span=4, slow_ema_span=40)


def test_breakout_on_new_high_needs_volume():
    closes = [100] * 10 + [105]
    r = _pivot(closes, [100.0] * 10 + [131.0])
    assert r["breakout"] is True and r["pivot_price"] == 100
    assert _pivot(closes, [100.0] * 10 + [130.0])["breakout"] is False  # exactly 1.3x is not over it


def test_breakout_does_not_require_closing_at_the_bars_own_high():
    r = _pivot([100] * 10 + [105], [100.0] * 10 + [200.0], highs=[100.0] * 10 + [109.0])
    assert r["breakout"] is True and r["pivot_price"] == 100


def test_close_equal_to_pivot_is_not_a_breakout():
    assert _pivot([100] * 11, [100.0] * 10 + [500.0])["breakout"] is False


def test_spike_earlier_in_window_sets_the_pivot_and_old_spike_does_not():
    vol = [100.0] * 10 + [500.0]
    inside = [100.0] * 11; inside[3] = 120.0   # oldest of the 7 bars before the latest
    outside = [100.0] * 11; outside[2] = 120.0
    assert _pivot([100] * 10 + [105], vol, inside)["pivot_price"] == 120
    assert _pivot([100] * 10 + [105], vol, inside)["breakout"] is False
    assert _pivot([100] * 10 + [105], vol, outside)["pivot_price"] == 100
    assert _pivot([100] * 10 + [105], vol, outside)["breakout"] is True


def test_latest_volume_is_not_part_of_its_own_average():
    # 7 prior bars average 100; including the latest would lift the bar it must clear
    assert _pivot([100] * 10 + [105], [100.0] * 10 + [135.0])["breakout"] is True


def test_breakout_history_length_is_window_plus_latest():
    assert _pivot([100] * 7)["pivot_price"] is None
    assert _pivot([100] * 8)["pivot_price"] == 100


def test_breakout_multiple_is_configurable():
    df = _df([100] * 10 + [105], [100.0] * 10 + [160.0])
    assert ind.find_pivot_breakout(df, 7, 4, 40, breakout_volume_multiple=1.7)["breakout"] is False


# ------------------------------------------------------------ open week

FRI = pd.Timestamp("2026-12-18", tz="UTC")


@pytest.mark.parametrize("now,is_open", [
    ("2026-12-14 09:30", True), ("2026-12-15 12:00", True), ("2026-12-16 12:00", True), ("2026-12-17 18:00", True),
    ("2026-12-18 15:59", True), ("2026-12-18 16:00", False), ("2026-12-19 10:00", False), ("2026-12-20 23:00", False),
])
def test_week_open_monday_to_weekend(now, is_open):
    assert ind.is_week_open(FRI, ny(now)) is is_open
    assert ind.is_week_open(FRI, ny(now).tz_convert("Asia/Bangkok")) is is_open


def test_holiday_friday_stays_open_until_the_usual_close():
    # 2026-12-25 is a market holiday: the week really ended Thursday
    xmas = pd.Timestamp("2026-12-25", tz="UTC")
    assert ind.is_week_open(xmas, ny("2026-12-24 18:00")) is True
    assert ind.is_week_open(xmas, ny("2026-12-25 16:00")) is False


def test_week_close_follows_new_york_dst():
    summer, winter = pd.Timestamp("2026-07-10", tz="UTC"), pd.Timestamp("2026-11-06", tz="UTC")
    at = lambda s: pd.Timestamp(s, tz="UTC")
    assert (ind.is_week_open(summer, at("2026-07-10 19:59")), ind.is_week_open(summer, at("2026-07-10 20:00"))) == (True, False)
    assert (ind.is_week_open(winter, at("2026-11-06 20:59")), ind.is_week_open(winter, at("2026-11-06 21:00"))) == (True, False)


def _daily(last_day, fetched_at):
    idx = pd.bdate_range("2024-12-02", last_day, tz="UTC")
    df = pd.DataFrame({c: 100.0 for c in ("Open", "High", "Low", "Close")} | {"Volume": 1000}, index=idx)
    df.attrs["fetched_at"] = fetched_at.tz_convert("UTC")
    return df


def test_bars_judge_the_week_by_when_prices_were_fetched():
    # cached Friday midday and read after the close: still a part-week
    _, open_ = report._bars(_daily("2026-12-18", ny("2026-12-18 12:00")), "week")
    assert open_ is True
    _, open_ = report._bars(_daily("2026-12-18", ny("2026-12-18 17:00")), "week")
    assert open_ is False
    # a stale cache from mid-week of an earlier week never turns into a full week
    _, open_ = report._bars(_daily("2026-12-09", ny("2026-12-09 12:00")), "week")
    assert open_ is True


def test_day_mode_never_flags_its_last_bar():
    daily = _daily("2026-12-16", ny("2026-12-16 12:00"))
    df, open_ = report._bars(daily, "day")
    assert df is daily and open_ is False


def test_fast_weekly_resample_matches_pandas():
    idx = pd.bdate_range("2026-01-01", periods=200, tz="UTC") + pd.Timedelta(hours=5)
    idx = idx.delete([10, 11, 12, 13, 14, 15, 50])  # an empty week and a short one
    rng = np.random.default_rng(1)
    df = pd.DataFrame(rng.uniform(50, 150, (len(idx), 4)), index=idx, columns=["Open", "High", "Low", "Close"])
    df["Volume"] = rng.integers(1, 10**9, len(idx))
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    expected = df.resample("W-FRI").agg(agg).dropna(subset=["Close"])
    pd.testing.assert_frame_equal(ind.resample_weekly(df), expected, check_exact=True, check_freq=False)
    df.iloc[7, 0] = np.nan  # falls back to pandas' NaN handling
    pd.testing.assert_frame_equal(
        ind.resample_weekly(df), df.resample("W-FRI").agg(agg).dropna(subset=["Close"]), check_freq=False)


# ------------------------------------------------- VDU ignores the open bar

CFG = {"vdu_recent_window_days": 1, "vdu_ma_window_days": 10, "vdu_max_ratio_pct": 70.0}


def test_stage4_vdu_reads_last_completed_week():
    df = _df([100] * 12, [100.0] * 11 + [10.0])
    vdu = lambda open_: stage4_entry_trigger(df, {}, CFG, last_bar_open=open_)["volume_dry_up"]
    assert vdu(False)["is_vdu"] is True                      # a finished quiet week counts
    assert vdu(True) == {"ratio_pct": 100.0, "is_vdu": False}  # the same bar mid-week doesn't
    dry = _df([100] * 12, [100.0] * 10 + [50.0, 5.0])
    assert stage4_entry_trigger(dry, {}, CFG, last_bar_open=True)["volume_dry_up"]["is_vdu"] is True


def test_vdu_unaffected_by_whatever_the_open_bar_holds():
    results = [stage4_entry_trigger(_df([100] * 12, [100.0] * 10 + [60.0, v]), {}, CFG, True)["volume_dry_up"]
               for v in (1.0, 50.0, 900.0)]
    assert results[0] == results[1] == results[2]


def test_vcp_final_contraction_vdu_ignores_open_bar():
    closes = [100] * 16 + [120, 100, 103, 112, 111, 112]
    run = lambda v, open_: vcp_analysis(_df(closes, [100.0] * 21 + [v]), None, 90, {"vdu_ma_window": 10}, open_)
    assert run(1.0, True)["final_contraction_vdu"]["ratio_pct"] is not None
    assert run(1.0, True)["final_contraction_vdu"] == run(900.0, True)["final_contraction_vdu"]
    assert run(1.0, False)["final_contraction_vdu"] != run(900.0, False)["final_contraction_vdu"]


def test_segment_and_final_leg_vdu_ignore_open_bar():
    quiet, busy = _df([100] * 15, [100.0] * 14 + [1.0]), _df([100] * 15, [100.0] * 14 + [900.0])
    assert ind.segment_vdu(quiet, 10, 14, 10, 70.0, True) == ind.segment_vdu(busy, 10, 14, 10, 70.0, True)
    assert ind.final_leg_readiness(quiet, 10, 14, vdu_ma_window=10, last_bar_open=True) == \
        ind.final_leg_readiness(busy, 10, 14, vdu_ma_window=10, last_bar_open=True)
    # 3 bars of which one is open: too few completed bars to judge volume
    assert ind.final_leg_readiness(quiet, 12, 14, vdu_ma_window=10, last_bar_open=True)["is_ready"] is None
    assert ind.final_leg_readiness(quiet, 12, 14, vdu_ma_window=10)["is_ready"] is not None


def test_flat_base_vdu_ignores_open_bar():
    closes = list(np.linspace(60, 100, 20)) + [95, 91, 95, 96, 95, 96, 95, 96]
    cfg = {"min_duration_bars": 5, "max_duration_bars": 40, "vdu_ma_window": 10, "prior_uptrend_lookback_bars": 12}
    run = lambda v: detect_flat_base(_df(closes, [100.0] * 27 + [v]), cfg, True)
    assert run(1.0)["found"] is True
    assert run(1.0)["base"]["volume_dry_up"] == run(900.0)["base"]["volume_dry_up"]
