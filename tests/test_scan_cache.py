import pandas as pd
import pytest

from src.trading import scan_cache as sc


def _results(n=100, missing=0, mrs=1.0, stale=False):
    rows = [{"ticker": f"T{i}", "stage": 2, "mansfield_rs": mrs, "mansfield_stale": stale} for i in range(n - missing)]
    return pd.DataFrame(rows + [{"ticker": f"M{i}", "error": "no price data"} for i in range(missing)])


@pytest.mark.parametrize("results,reason", [
    (_results(), None),
    (_results(missing=5), None),
    (_results(missing=6), "prices"),
    (_results(mrs=None), "benchmark"),
    (_results(stale=True), "benchmark"),
    (pd.DataFrame(), "prices"),
])
def test_degraded_reason(results, reason):
    assert sc.degraded_reason(results, 5) == reason


@pytest.fixture
def scans(monkeypatch):
    state = {"calls": 0, "results": _results()}

    def fake_scan(*args):
        state["calls"] += 1
        return state["results"]

    monkeypatch.setattr(sc, "get_price_histories", lambda tickers, **k: {})
    monkeypatch.setattr(sc, "broad_returns_from", lambda prices: {})
    monkeypatch.setattr(sc, "scan_universe", fake_scan)
    sc._cached_scan.clear()
    yield state
    sc._cached_scan.clear()


WED, AFTER_CLOSE = pd.Timestamp("2026-12-16 17:00", tz="UTC"), pd.Timestamp("2026-12-18 21:00", tz="UTC")


def test_good_scan_is_reused(scans):
    first = sc.get_scan(["A"], {}, "week", WED)
    again = sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 1 and first["scanned_at"] == again["scanned_at"]


@pytest.mark.parametrize("bad", [_results(missing=50), _results(mrs=None)])
def test_degraded_scan_is_returned_but_never_cached(scans, bad):
    scans["results"] = bad
    assert sc.get_scan(["A"], {}, "week", WED)["degraded"]
    sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 2
    scans["results"] = _results()  # data is back: the next run shows it, then keeps it
    assert sc.get_scan(["A"], {}, "week", WED)["degraded"] is None
    sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 3


def test_everything_that_affects_the_result_is_in_the_key(scans):
    sc.get_scan(["A"], {}, "week", WED)
    sc.get_scan(["A", "B"], {}, "week", WED)
    sc.get_scan(["A"], {"trading": {"x": 1}}, "week", WED)
    sc.get_scan(["A"], {}, "day", WED)
    assert scans["calls"] == 4
    sc.get_scan(["A"], {}, "week", AFTER_CLOSE)
    assert scans["calls"] == 5


def test_refresh_drops_the_cached_scan(scans):
    sc.get_scan(["A"], {}, "week", WED)
    sc.refresh(["A"], {})
    sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 2


@pytest.mark.parametrize("now,state", [
    ("2026-12-14 09:00", "2026-12-18:open"), ("2026-12-18 15:59", "2026-12-18:open"),
    ("2026-12-18 16:00", "2026-12-18:closed"), ("2026-12-20 12:00", "2026-12-18:closed"),
    ("2026-12-21 00:00", "2026-12-25:open"),
])
def test_week_state(now, state):
    assert sc.week_state(pd.Timestamp(now, tz="America/New_York")) == state
