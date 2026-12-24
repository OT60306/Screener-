"""The Failure page with a synthetic scan; no network."""
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.common import data_fetch, market_index, universe
from src.trading import report, scan_cache

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "4_The_Failure.py")


def _row(t, stage=4, slope="down", **kw):
    return {"ticker": t, "stage": stage, "wma30_slope": slope, "wma30_slope_weeks": 6, "vs_wma30_pct": -8.0,
            "mansfield_rs": -4.0, "mansfield_direction": "down", "avg_volume_50d": 3e6, "last_close": 40.0,
            "rs_rating": 15.0, "levels_evaluated": True, "support_price": 35.0, "support_pct": -12.5,
            "resistance_price": 48.0, "resistance_pct": 20.0, "pct_from_52w_high": -40.0,
            "below_40wk_sma": True, "down_up_volume_ratio": 1.4, **kw}


def _run(monkeypatch, rows, bench="ok", infos=None):
    infos = infos or {}
    results = pd.DataFrame(rows)
    now = pd.Timestamp("2026-12-22 15:00", tz="UTC")
    monkeypatch.setattr(scan_cache, "get_scan", lambda pool, cfg, tf: {
        "results": results, "missing": [], "benchmark": bench, "prices_to": now, "prices_from": now,
        "broad_returns": {}, "degraded": None, "scanned_at": now})
    monkeypatch.setattr(data_fetch, "get_info", lambda t, ttl_hours=168: infos.get(t))
    monkeypatch.setattr(market_index, "get_broad_market_universe", lambda: list(results["ticker"]))
    monkeypatch.setattr(market_index, "get_sp500_sector_map", lambda: {"AAA": "Energy"})
    monkeypatch.setattr(universe, "load_universe", lambda path: [])
    monkeypatch.setattr(report, "stock_detail", lambda *a, **k: {"error": "detail skipped in test"})
    st.cache_data.clear()  # the page caches short data by ticker list
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    assert not at.exception, at.exception
    return at


def test_tables_apply_short_ratio_and_leave_out_missing(monkeypatch):
    rows = [_row("AAA"), _row("BBB"), _row("NOSHORT"), _row("TOP", stage=3, slope="flat"), _row("UP", stage=2, slope="up")]
    infos = {"AAA": {"shortRatio": 1.5, "shortPercentOfFloat": 0.05}, "BBB": {"shortRatio": 6.0},
             "TOP": {"shortRatio": 2.0}}
    at = _run(monkeypatch, rows, infos=infos)
    heads = [h.value for h in at.subheader]
    assert "1. Stage 4 — Declining (1)" in heads and "2. Stage 3 — Topping (watchlist) (1)" in heads
    t4, t3 = (d.value for d in at.dataframe)
    assert t4["Ticker"].tolist() == ["AAA"] and t4["Sector"].tolist() == ["Energy"]
    assert t4["Short ratio (days)"].tolist() == ["1.50"]
    assert t3["Ticker"].tolist() == ["TOP"]
    captions = " | ".join(str(c.value) for c in at.caption)
    assert "1 with short ratio ≥ 4" in captions and "1 with no short-interest data (NOSHORT)" in captions
    assert at.selectbox[0].options == ["AAA", "TOP"]


def test_missing_benchmark_says_not_evaluated(monkeypatch):
    at = _run(monkeypatch, [_row("AAA", mansfield_rs=None, mansfield_direction=None)], bench="missing")
    assert any("Mansfield RS can't be calculated" in w.value for w in at.warning)
    assert any("Not evaluated" in i.value for i in at.info)


def test_empty_scan(monkeypatch):
    at = _run(monkeypatch, [{"ticker": "X", "error": "no price data"}])
    assert [i.value for i in at.info].count("No stock passes every rule right now.") == 2
    assert any("No stocks to inspect" in i.value for i in at.info)


def test_short_data_outage_is_a_warning_not_an_empty_result(monkeypatch):
    at = _run(monkeypatch, [_row("AAA"), _row("BBB"), _row("CCC")], infos={})
    assert any("could not be loaded for 3 of 3" in w.value for w in at.warning)


def test_suspect_short_data_is_flagged_not_dropped(monkeypatch):
    infos = {"AAA": {"shortRatio": 0.03, "shortPercentOfFloat": 0.0001}, "BBB": {"shortRatio": 2.0, "shortPercentOfFloat": 0.03}}
    at = _run(monkeypatch, [_row("AAA"), _row("BBB")], infos=infos)
    t4 = at.dataframe[0].value
    assert dict(zip(t4["Ticker"], t4["Short check"])) == {"AAA": "⚠ suspect", "BBB": "ok"}
    assert any("1 row(s) marked 'suspect'" in str(c.value) for c in at.caption)


def test_stale_benchmark_note_on_each_non_empty_table(monkeypatch):
    rows = [_row("AAA"), _row("TOP", stage=3, slope="flat")]
    infos = {"AAA": {"shortRatio": 1.5}, "TOP": {"shortRatio": 2.0}}
    at = _run(monkeypatch, rows, bench="stale", infos=infos)
    notes = [c for c in at.caption if "prices are out of date, so the Mansfield RS" in str(c.value)]
    assert len(notes) == 2
    fresh = _run(monkeypatch, rows, bench=None, infos=infos)
    assert not any("prices are out of date" in str(c.value) for c in fresh.caption)
