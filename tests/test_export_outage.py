"""The scheduled export must try every ticker: one that fails is retried at the
next step that needs it, and an outage never shrinks the RS ranking pool."""
import json
import sys
from collections import Counter

import pytest

import scan_export
from src.trading import report

WATCHLIST = [f"W{i:02d}" for i in range(12)]
BROAD = [f"T{i:03d}" for i in range(80)] + WATCHLIST[:10]


@pytest.fixture
def export(net, monkeypatch, tmp_path):
    net["days"] = 300
    monkeypatch.setattr(scan_export, "load_universe", lambda path: WATCHLIST)
    monkeypatch.setattr(report, "get_broad_market_universe", lambda: BROAD)
    pools = []
    real = report.ind.rs_rating
    monkeypatch.setattr(report.ind, "rs_rating", lambda returns: pools.append(len(returns)) or real(returns))

    def run():
        for f in tmp_path.rglob("price_*.json"):
            f.unlink()
        net["calls"].clear()
        pools.clear()
        report._broad_market_weighted_returns.clear()
        monkeypatch.setattr(sys, "argv", ["scan_export.py", "--output", str(tmp_path / "out.json")])
        scan_export.main()
        out = json.loads((tmp_path / "out.json").read_text())
        return out["trading_scan"], Counter(net["calls"]), pools[0]

    yield run
    report._broad_market_weighted_returns.clear()


def _fails_first(net, tickers, times, how):
    net["fail"] = lambda t: how if t in tickers and net["calls"].count(t) <= times else None


def test_errors_that_clear_within_the_retries_change_nothing(net, export):
    clean, calls, pool = export()
    assert pool == len(set(BROAD + WATCHLIST)) and set(calls.values()) == {1}
    down = set(BROAD[15:65]) | set(WATCHLIST)
    _fails_first(net, down, 2, "raise")
    rows, calls, pool = export()
    assert rows == clean and pool == len(set(BROAD + WATCHLIST))
    assert {calls[t] for t in down} == {3}


def test_outage_midway_costs_only_the_tickers_it_hit(net, export):
    clean, _, full = export()
    down = set(BROAD[15:65])
    _fails_first(net, down, 1, "empty")
    rows, calls, pool = export()
    assert pool == full - len(down)  # everything before and after the outage is in the ranking
    assert all(calls[t] == 1 for t in set(BROAD + WATCHLIST))
    assert {r["market_health_match_pct"] for r in rows} == {r["market_health_match_pct"] for r in clean}


def test_outage_at_the_start_is_retried_at_the_next_step(net, export):
    _, _, full = export()
    _fails_first(net, set(WATCHLIST), 1, "empty")
    rows, calls, pool = export()
    assert all(r["error"] == "no price data" for r in rows)
    assert {calls[t] for t in WATCHLIST} == {2} and pool == full


def test_slow_source_is_waited_for(net, export):
    clean, _, _ = export()
    net["per_call"] = 15.0
    assert export()[0] == clean
