"""The scheduled export must try every ticker: one that fails is retried at the
next step that needs it, and an outage never shrinks the RS ranking pool further
than the tickers it hit. A scan missing too much is refused: the file already
there stays."""
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import pytest

import scan_export
from src.common import data_fetch
from src.trading import report
from src.value import report as value_report

WATCHLIST = [f"W{i:02d}" for i in range(12)]
BROAD = [f"T{i:03d}" for i in range(80)] + WATCHLIST[:10]
OLD = b'{"the": "last good scan"}\r\n'


STATEMENTS = {
    "financials": {"Total Revenue": [110.0, 100.0], "Net Income": [12.0, 10.0],
                   "Operating Income": [16.0, 14.0]},
    "balance_sheet": {"Total Assets": [200.0, 190.0], "Total Debt": [20.0, 25.0], "Common Stock Equity": [90.0, 80.0]},
    "cashflow": {"Operating Cash Flow": [15.0, 12.0], "Capital Expenditure": [-5.0, -4.0]},
}


@pytest.fixture
def gaps(net, monkeypatch):
    """Gives the fake yfinance complete fundamentals, except {attribute:
    tickers without it}, and without the line items in gaps["rows"]."""
    gaps = {"financials": set(), "balance_sheet": set(), "cashflow": set(), "info": set(), "rows": set()}

    def statement(attr):
        rows = {k: v for k, v in STATEMENTS[attr].items() if k not in gaps["rows"]}
        return pd.DataFrame.from_dict(rows, orient="index", columns=["2025", "2024"])

    for attr in STATEMENTS:
        monkeypatch.setattr(data_fetch.yf.Ticker, attr, property(
            lambda self, a=attr: pd.DataFrame() if self.ticker in gaps[a] else statement(a)))
    monkeypatch.setattr(data_fetch.yf.Ticker, "info", property(
        lambda self: {} if self.ticker in gaps["info"] else {"shortName": f"{self.ticker} Inc", "marketCap": 1000.0}))
    return gaps


@pytest.fixture
def export(net, gaps, monkeypatch, tmp_path):
    net["days"] = 300
    monkeypatch.setattr(scan_export, "load_universe", lambda path: WATCHLIST)
    monkeypatch.setattr(report, "get_broad_market_universe", lambda: BROAD)
    cfg = scan_export.load_config()
    cfg["export"]["min_rs_universe"] = 80  # BROAD has 90
    monkeypatch.setattr(scan_export, "load_config", lambda: cfg)
    scans = []
    real_scan = report.scan_universe
    monkeypatch.setattr(report, "scan_universe", lambda *a, **k: scans.append(real_scan(*a, **k)) or scans[-1])
    pools = []
    real = report.ind.rs_rating
    monkeypatch.setattr(report.ind, "rs_rating", lambda returns: pools.append(len(returns)) or real(returns))

    def run(refused=None):
        """(trading rows, price downloads by ticker, ranking size). `refused`:
        the reason expected; such a scan's rows are never written, so they come
        from the scan itself."""
        for f in tmp_path.rglob("price_*.json"):
            f.unlink()
        net["calls"].clear()
        pools.clear()
        monkeypatch.setattr(sys, "argv", ["scan_export.py", "--output", str(tmp_path / "out.json")])
        if refused:
            with pytest.raises(SystemExit) as stop:  # a text code = printed to stderr, exit code 1
                scan_export.main()
            assert refused in stop.value.code
            rows = scans[-1].to_dict(orient="records")
        else:
            scan_export.main()
            rows = json.loads((tmp_path / "out.json").read_text())["trading_scan"]
        return rows, Counter(net["calls"]), pools[0]

    return run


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
    rows, calls, pool = export(refused="only 40 of 90 broad market tickers")
    assert pool == full - len(down)  # everything before and after the outage is in the ranking
    assert all(calls[t] == 1 for t in set(BROAD + WATCHLIST))
    assert {r["market_health_match_pct"] for r in rows} == {r["market_health_match_pct"] for r in clean}


def test_outage_at_the_start_is_retried_at_the_next_step(net, export):
    _, _, full = export()
    _fails_first(net, set(WATCHLIST), 1, "empty")
    rows, calls, pool = export(refused="12 of 12 watchlist tickers")
    assert all(r["error"] == "no price data" for r in rows)
    assert {calls[t] for t in WATCHLIST} == {2} and pool == full


def test_slow_source_is_waited_for(net, export):
    clean, _, _ = export()
    net["per_call"] = 15.0
    assert export()[0] == clean


KINDS = {"financials": "income statement", "balance_sheet": "balance sheet", "cashflow": "cash flow", "info": "info"}


def _always(net, tickers):
    net["fail"] = lambda t: "empty" if t in tickers else None


def test_good_day_replaces_the_file(export, tmp_path, capsys):
    (tmp_path / "out.json").write_bytes(OLD)
    export()
    out = json.loads((tmp_path / "out.json").read_text())
    assert list(out) == ["generated_at", "universe_file", "ticker_count", "trading_scan", "health_leaderboard"]
    assert len(out["trading_scan"]) == len(WATCHLIST)
    assert out["health_leaderboard"] and all(r["health_score"] is not None for r in out["health_leaderboard"])
    assert {r["coverage_pct"] for r in out["health_leaderboard"]} == {100.0}
    assert "WARNING" not in capsys.readouterr().err
    assert not list(tmp_path.glob("*.tmp"))


def test_leaderboard_keeps_its_configured_size(export, tmp_path):
    cfg = scan_export.load_config()
    cfg["value"]["top_leaderboard_size"] = 5
    export()
    written = json.loads((tmp_path / "out.json").read_text())["health_leaderboard"]
    expected = value_report.scan_leaderboard(WATCHLIST, cfg).to_dict(orient="records")
    assert len(written) == 5 and written == json.loads(json.dumps(expected, default=str))


def test_a_few_bad_tickers_still_write(net, gaps, export, capsys):
    _always(net, {"W11", "T001", "T002", "T003"})  # 1 of 12 in the watchlist, 3 of 90 in the pool
    for kind in KINDS:
        gaps[kind] = {"W00", "W01", "W02"}  # 3 of 12: exactly the 25% allowed
    rows, _, _ = export()
    assert "3 of 12 watchlist tickers" in capsys.readouterr().err
    assert [r["ticker"] for r in rows if r.get("error") == "no price data"] == ["W11"]


def test_a_bear_market_is_not_a_missing_benchmark(export, monkeypatch):
    monkeypatch.setattr(report, "evaluate_market_health", lambda *a, **k: {"match_pct": 0.0})
    rows, _, _ = export()
    assert {r["market_health_match_pct"] for r in rows} == {0.0}


def test_renamed_revenue_row_is_written_with_a_warning(gaps, export, tmp_path, capsys):
    """Yahoo, 8-17 Dec 2026: statements there, but without "Total Revenue"; here
    without "Operating Revenue" to replace it either."""
    gaps["rows"] = {"Total Revenue"}
    export()
    health = json.loads((tmp_path / "out.json").read_text())["health_leaderboard"]
    assert {r["coverage_pct"] for r in health} == {66.7}
    assert "WARNING: Health Score uses only part of its inputs for 12 of 12" in capsys.readouterr().err


def test_operating_revenue_fills_in_and_ends_the_warning(gaps, export, tmp_path, monkeypatch, capsys):
    def health():
        export()
        return json.loads((tmp_path / "out.json").read_text())["health_leaderboard"]

    complete = health()
    for f in tmp_path.rglob("stmts_*.json"):
        f.unlink()
    income = STATEMENTS["financials"]
    monkeypatch.setitem(STATEMENTS, "financials", {**income, "Operating Revenue": income["Total Revenue"]})
    gaps["rows"] = {"Total Revenue"}
    assert health() == complete and {r["coverage_pct"] for r in complete} == {100.0}
    assert "WARNING" not in capsys.readouterr().err


def test_universe_list_is_read_once(export, monkeypatch):
    reads = []
    monkeypatch.setattr(report, "get_broad_market_universe", lambda: reads.append(1) or BROAD)
    export()
    assert len(reads) == 1


def _everything_down(net, gaps):
    net["fail"] = lambda t: "raise"
    for kind in KINDS:
        gaps[kind] = set(WATCHLIST)


BAD = {
    "everything down": (_everything_down, "12 of 12 watchlist tickers"),
    "watchlist": (lambda net, gaps: _always(net, {"W09", "W10", "W11"}), "no price data for 3 of 12"),
    "pool": (lambda net, gaps: _always(net, set(BROAD[:10])), "only 80 of 90 broad market tickers"),
    "benchmark": (lambda net, gaps: _always(net, {"SPY"}), "benchmark SPY"),
    "benchmark back for the second read": (lambda net, gaps: _fails_first(net, {"SPY"}, 1, "empty"), "benchmark SPY"),
    "Health Score": (
        lambda net, gaps: [gaps[k].update(WATCHLIST[:4]) for k in KINDS], "no Health Score for 4 of 12"),
    **{f"{name}, {n} tickers": (lambda net, gaps, k=kind, n=n: gaps[k].update(WATCHLIST[:n]), f"no {name} for {n} of 12")
       for kind, name in KINDS.items() for n in (4, 12)},
}


@pytest.mark.parametrize("old", [OLD, None], ids=["old file", "no old file"])
@pytest.mark.parametrize("case", BAD)
def test_bad_scan_is_refused(net, gaps, export, tmp_path, case, old):
    break_it, reason = BAD[case]
    out = tmp_path / "out.json"
    if old:
        out.write_bytes(old)
    break_it(net, gaps)
    export(refused=reason)
    assert (out.read_bytes() if out.exists() else None) == old
    assert not list(tmp_path.glob("*.tmp"))


def test_fallback_list_is_refused(export, monkeypatch, tmp_path):
    (tmp_path / "out.json").write_bytes(OLD)
    monkeypatch.setattr(report, "get_broad_market_universe", lambda: BROAD[:40])
    export(refused="has only 40 tickers")
    assert (tmp_path / "out.json").read_bytes() == OLD


def test_crash_while_writing_keeps_the_old_file(export, monkeypatch, tmp_path):
    (tmp_path / "out.json").write_bytes(OLD)
    real = Path.write_text

    def half(self, text, *args, **kwargs):
        if not self.name.startswith("out.json"):
            return real(self, text, *args, **kwargs)
        real(self, text[: len(text) // 2])
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", half)
    with pytest.raises(OSError, match="disk full"):
        export()
    assert (tmp_path / "out.json").read_bytes() == OLD
    assert not list(tmp_path.glob("*.tmp"))


def test_limits_in_config_accept_a_normal_day():
    limits = scan_export.load_config()["export"]
    assert set(limits) == {"max_missing_price_pct", "min_rs_universe", "max_unranked_pct", "max_missing_health_pct"}
    assert 161 < limits["min_rs_universe"] < 503  # CSV fallback + NASDAQ-100 < limit < S&P 500 alone
