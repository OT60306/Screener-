"""Sector Screening page (pages/3_Health_Scorecard.py) with synthetic sector
data: SPY missing, SPY stale, and the normal case. No network."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.market import stage_cycle
from src.trading.indicators import resample_weekly

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "3_Health_Scorecard.py")
DAYS = 520


def _daily(closes):
    idx = pd.bdate_range("2024-01-01", periods=len(closes), tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1000.0}, index=idx)


def _row(name, etf, growth):
    d = _daily(100 * growth ** np.arange(DAYS))
    w = resample_weekly(d)
    return {"sector": name, "ticker": etf, "daily": d, "weekly": w, "breadth": None, "divergence": None,
            "trend": stage_cycle.price_vs_wma(w, 30), "breadth_n": 0}


def _run(monkeypatch, bench_daily):
    rows = [_row("Information Technology", "XLK", 1.002), _row("Utilities", "XLU", 0.999)]
    monkeypatch.setattr(stage_cycle, "build_sector_cycles", lambda cfg: {
        "sectors": rows, "breadth_fresh": True, "benchmark": "SPY", "benchmark_daily": bench_daily})
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    assert not at.exception
    return at


def _all_text(at):
    return " | ".join([m.value for m in at.markdown] + [str(m.value) for m in at.caption]
                      + [w.value for w in at.warning])


def test_normal_case_has_verdicts_and_no_stale_warning(monkeypatch):
    at = _run(monkeypatch, _daily(np.full(DAYS, 100.0)))
    assert not any("ends before" in w.value for w in at.warning)
    assert "Information Technology (XLK)" in _all_text(at)
    assert len(at.get("plotly_chart")) >= 4


def test_missing_spy_shows_na_not_none_right_now(monkeypatch):
    at = _run(monkeypatch, None)
    assert any("SPY data is unavailable" in w.value for w in at.warning)
    written = [m.value for m in at.markdown]
    assert written.count("n/a") == 3
    assert "None right now" not in written


def test_stale_spy_warns_with_the_week_the_reads_end(monkeypatch):
    at = _run(monkeypatch, _daily(np.full(DAYS, 100.0)).iloc[:-15])
    warn = next(w.value for w in at.warning if "ends before" in w.value)
    assert "as of the week ending" in warn


def test_spy_one_day_behind_is_a_note_not_a_stale_warning(monkeypatch):
    at = _run(monkeypatch, _daily(np.full(DAYS, 100.0)).iloc[:-1])
    assert not any("ends before" in w.value for w in at.warning)
    assert any("a day behind" in str(c.value) for c in at.caption)


def test_short_history_everywhere_explains_the_na(monkeypatch):
    short = [{**_row("Utilities", "XLU", 1.0), "daily": _daily(np.full(25, 100.0))}]
    short[0]["weekly"] = resample_weekly(short[0]["daily"])
    monkeypatch.setattr(stage_cycle, "build_sector_cycles", lambda cfg: {
        "sectors": short, "breadth_fresh": True, "benchmark": "SPY", "benchmark_daily": _daily(np.full(25, 100.0))})
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    assert not at.exception
    assert any("enough price history" in w.value for w in at.warning)
