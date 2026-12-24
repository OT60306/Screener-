import numpy as np
import pandas as pd

from src.trading import failure as f


def _row(t, stage=4, slope="down", vs=-5.0, mrs=-3.0, mdir="down", vol=2e6, close=50.0, rs=20.0, **kw):
    return {"ticker": t, "stage": stage, "wma30_slope": slope, "vs_wma30_pct": vs, "mansfield_rs": mrs,
            "mansfield_direction": mdir, "avg_volume_50d": vol, "last_close": close, "rs_rating": rs, **kw}


def _results(*rows):
    return pd.DataFrame(list(rows))


def _tickers(df):
    return df["ticker"].tolist()


def test_stage4_needs_falling_wma_price_below_and_weak_mansfield():
    res = _results(
        _row("OK"),
        _row("MRS_POS_UP", mrs=2.0, mdir="up"),
        _row("MRS_POS_DOWN", mrs=2.0, mdir="down"),      # pointing down is enough
        _row("MRS_NEG_UP", mrs=-1.0, mdir="up"),          # below 0 is enough
        _row("ABOVE", vs=1.0),
        _row("THIN", vol=500_000),
        _row("CHEAP", close=5.0),
        _row("NO_MRS", mrs=None, mdir=None),
        _row("ERR", error="no price data"),
        _row("S2", stage=2, slope="up"),
    )
    c = f.technical_candidates(res, {})
    assert _tickers(c["stage4"]) == ["OK", "MRS_POS_DOWN", "MRS_NEG_UP"]
    assert _tickers(c["stage3"]) == []


def test_stage3_needs_flat_wma():
    res = _results(_row("FLAT", stage=3, slope="flat"), _row("RISING", stage=3, slope="up"),
                   _row("ABOVE_FLAT", stage=3, slope="flat", vs=2.0))
    c = f.technical_candidates(res, {})
    assert _tickers(c["stage3"]) == ["FLAT"]
    assert _tickers(c["stage4"]) == []


def test_config_overrides_thresholds():
    res = _results(_row("A", vol=600_000, close=8.0))
    assert _tickers(f.technical_candidates(res, {})["stage4"]) == []
    cfg = {"failure": {"min_avg_volume_50d": 500_000, "min_price": 5}}
    assert _tickers(f.technical_candidates(res, cfg)["stage4"]) == ["A"]


def test_empty_and_missing_columns_do_not_crash():
    assert f.technical_candidates(pd.DataFrame(), {})["stage4"].empty
    only_err = pd.DataFrame([{"ticker": "X", "error": "no price data"}])
    c = f.technical_candidates(only_err, {})
    assert c["stage4"].empty and c["stage3"].empty


def test_short_filter_keeps_below_max_drops_missing_and_ranks_weakest_first():
    table = _results(_row("A", rs=30, mrs=-1), _row("B", rs=10, mrs=-2), _row("C", rs=10, mrs=-5),
                     _row("HIGH", rs=5), _row("NONE", rs=1), _row("EXACT", rs=2))
    short = {"A": {"short_ratio": 1.0}, "B": {"short_ratio": 3.9}, "C": {"short_ratio": 0.5},
             "HIGH": {"short_ratio": 7.0}, "EXACT": {"short_ratio": 4.0}}
    out = f.apply_short_filter(table, short, {})
    assert _tickers(out["table"]) == ["C", "B", "A"]
    assert out["no_data"] == ["NONE"] and sorted(out["too_high"]) == ["EXACT", "HIGH"]


def test_short_filter_on_empty_table():
    out = f.apply_short_filter(_results(_row("A")).iloc[:0], {}, {})
    assert out["table"].empty and out["no_data"] == [] and out["too_high"] == []


def test_parse_short_info():
    now = pd.Timestamp("2026-12-23", tz="UTC")
    info = {"shortRatio": 3.23, "shortPercentOfFloat": 0.0114, "dateShortInterest": 1795996800,
            "earningsTimestamp": 1793653200, "earningsTimestampStart": 1801170000}
    p = f.parse_short_info(info, now)
    assert p["short_ratio"] == 3.23 and abs(p["short_pct_float"] - 1.14) < 1e-9
    assert p["short_date"] == pd.Timestamp("2026-11-30", tz="UTC")
    assert p["next_earnings"] > now  # the past earnings date is skipped
    blank = f.parse_short_info(None, now)
    assert all(v is None for v in blank.values())
    assert f.parse_short_info({"shortRatio": "n/a", "shortPercentOfFloat": True}, now)["short_ratio"] is None
    assert f.parse_short_info({"shortRatio": -1}, now)["short_ratio"] is None


def test_fetch_short_info_never_raises():
    def get_info(t):
        if t == "BAD":
            raise RuntimeError("boom")
        return {"shortRatio": 2.0} if t == "OK" else None
    out, failed = f.fetch_short_info(["OK", "BAD", "NONE"], get_info)
    assert out["OK"]["short_ratio"] == 2.0
    assert out["BAD"]["short_ratio"] is None and out["NONE"]["short_ratio"] is None
    assert failed == 2
    assert f.fetch_short_info([], get_info) == ({}, 0)


def test_fetch_short_info_stops_after_repeated_failures():
    calls = []
    def get_info(t):
        calls.append(t)
        return None
    out, failed = f.fetch_short_info([f"T{i}" for i in range(50)], get_info, max_workers=1, max_failures=5)
    assert len(calls) == 5 and failed == 50 and len(out) == 50


def test_zero_short_ratio_is_no_data():
    assert f.parse_short_info({"shortRatio": 0})["short_ratio"] is None


def _weekly(closes, vols):
    idx = pd.date_range("2025-01-03", periods=len(closes), freq="W-FRI", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.02, "Low": c * 0.98, "Close": c, "Volume": vols}, index=idx)


def test_failure_columns():
    closes = list(np.linspace(100, 60, 60))
    vols = [1000.0] * 60
    weekly = _weekly(closes, vols)
    idx = pd.bdate_range("2025-01-01", periods=60, tz="UTC")
    daily = pd.DataFrame({"Close": 10.0, "Volume": 2_000_000.0, "High": 10.0, "Low": 10.0, "Open": 10.0}, index=idx)
    out = f.failure_columns(daily, weekly, last_bar_open=False)
    assert out["avg_volume_50d"] == 2_000_000 and out["avg_dollar_volume_50d"] == 20_000_000
    assert out["below_40wk_sma"] is True
    assert out["pct_from_52w_high"] < -30
    assert out["down_up_volume_ratio"] is None  # no up weeks in a straight decline

    # alternate down weeks on heavy volume, up weeks on light volume
    closes = [100.0 + (i % 2) for i in range(60)]
    vols = [3000.0 if i % 2 == 0 else 1000.0 for i in range(60)]
    out = f.failure_columns(None, _weekly(closes, vols), last_bar_open=False)
    assert out["down_up_volume_ratio"] == 3.0
    assert out["avg_volume_50d"] is None


def test_failure_columns_short_or_missing_history():
    assert f.failure_columns(None, None, False)["pct_from_52w_high"] is None
    short = _weekly([10.0] * 5, [1.0] * 5)
    out = f.failure_columns(None, short, False)
    assert out["below_40wk_sma"] is None and out["down_up_volume_ratio"] is None


def test_stage4_needs_rs_rating_below_30_but_stage3_does_not():
    res = _results(_row("WEAK", rs=29.9), _row("AT30", rs=30.0), _row("STRONG", rs=55.0), _row("NORS", rs=None),
                   _row("TOP", stage=3, slope="flat", rs=60.0))
    c = f.technical_candidates(res, {})
    assert _tickers(c["stage4"]) == ["WEAK"]
    assert _tickers(c["stage3"]) == ["TOP"]
    assert _tickers(f.technical_candidates(res, {"failure": {"stage4_max_rs_rating": 60}})["stage4"]) == [
        "WEAK", "AT30", "STRONG"]


def test_technical_candidates_columnless_frame_keeps_ticker_column():
    out = f.technical_candidates(pd.DataFrame())
    assert "ticker" in out["stage4"].columns and "ticker" in out["stage3"].columns


def test_tiny_short_interest_is_kept_but_flagged_suspect():
    table = _results(_row("LOWR"), _row("LOWP"), _row("OK"), _row("EDGE"), _row("NOPCT"))
    short = {"LOWR": {"short_ratio": 0.04, "short_pct_float": 3.0},
             "LOWP": {"short_ratio": 1.5, "short_pct_float": 0.1},
             "OK": {"short_ratio": 2.0, "short_pct_float": 2.0},
             "EDGE": {"short_ratio": 0.2, "short_pct_float": 0.5},
             "NOPCT": {"short_ratio": 1.0, "short_pct_float": None}}
    out = f.apply_short_filter(table, short, {})
    flags = dict(zip(out["table"]["ticker"], out["table"]["short_suspect"]))
    assert flags == {"LOWR": True, "LOWP": True, "OK": False, "EDGE": False, "NOPCT": False}
    strict = f.apply_short_filter(table, short, {"failure": {"suspect_max_short_ratio": 1.1}})
    assert dict(zip(strict["table"]["ticker"], strict["table"]["short_suspect"]))["NOPCT"] == True
