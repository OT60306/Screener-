import threading
import time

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
    assert sc.degraded_reason(results, 5, sc.benchmark_status(results)) == reason


def _prices(last_day="2026-12-16", fetched_at=None):
    df = pd.DataFrame({"Close": 1.0}, index=pd.DatetimeIndex([last_day], tz="UTC"))
    df.attrs["fetched_at"] = fetched_at if fetched_at is not None else pd.Timestamp.now(tz="UTC")
    return df


@pytest.fixture
def scans(monkeypatch):
    state = {"calls": 0, "results": _results(), "clock": 1000.0}

    def fake_scan(*args):
        state["calls"] += 1
        return state["results"]

    monkeypatch.setattr(sc, "get_price_histories", lambda tickers, **k: {t: _prices() for t in tickers})
    monkeypatch.setattr(sc, "get_price_history", lambda t, **k: _prices())
    monkeypatch.setattr(sc, "broad_returns_from", lambda *a: {})
    monkeypatch.setattr(sc, "scan_universe", fake_scan)
    monkeypatch.setattr(sc, "_clock", lambda: state["clock"])
    monkeypatch.setattr(sc, "_last_refresh", None)
    monkeypatch.setattr(sc, "_degraded_scans", {})
    sc._cooldown.clear()
    sc._cached_scan.clear()
    yield state
    sc._cooldown.clear()
    sc._cached_scan.clear()


WED, AFTER_CLOSE = pd.Timestamp("2026-12-16 17:00", tz="UTC"), pd.Timestamp("2026-12-18 21:00", tz="UTC")


def test_good_scan_is_reused(scans):
    first = sc.get_scan(["A"], {}, "week", WED)
    again = sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 1 and first["scanned_at"] == again["scanned_at"]


@pytest.mark.parametrize("bad", [_results(missing=50), _results(mrs=None), _results(stale=True)])
def test_degraded_scan_is_kept_briefly_then_recovers(scans, bad):
    scans["results"] = bad
    first = sc.get_scan(["A"], {}, "week", WED)
    scans["results"] = _results()  # data is back, but the degraded scan is still recent
    scans["clock"] += 89
    again = sc.get_scan(["A"], {}, "week", WED)
    assert first["degraded"] and again["degraded"] and scans["calls"] == 1
    scans["clock"] += 2  # past 90 s: far short of the normal 30 minutes
    assert sc.get_scan(["A"], {}, "week", WED)["degraded"] is None
    sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 2


def test_degraded_ttl_comes_from_config(scans):
    scans["results"] = _results(missing=50)
    cfg = {"cache": {"scan_degraded_ttl_seconds": 10}}
    sc.get_scan(["A"], cfg, "week", WED)
    scans["clock"] += 11
    sc.get_scan(["A"], cfg, "week", WED)
    assert scans["calls"] == 2


def test_refresh_clears_a_degraded_scan(scans):
    scans["results"] = _results(missing=50)
    sc.get_scan(["A"], {}, "week", WED)
    scans["results"] = _results()
    assert sc.refresh(["A"], {})["status"] == "updated"
    assert sc.get_scan(["A"], {}, "week", WED)["degraded"] is None


def test_few_missing_tickers_are_listed_and_still_cached(scans):
    scans["results"] = _results(missing=3)
    scan = sc.get_scan(["A"], {}, "week", WED)
    assert scan["missing"] == ["M0", "M1", "M2"] and scan["degraded"] is None
    sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 1


# ------------------------------------------------------ benchmark behind

def _bench(monkeypatch, bench_day, after_refetch, stock_days=("2026-12-21",) * 3):
    """Fakes SPY's cache: ttl-0.083h requests return `after_refetch`."""
    asked = []

    def history(ticker, ttl_hours=6, limit=None):
        asked.append(ttl_hours)
        return _prices(bench_day if ttl_hours == 6 else after_refetch)

    monkeypatch.setattr(sc, "get_price_history", history)
    behind = sc._catch_up_benchmark({str(i): _prices(d) for i, d in enumerate(stock_days)}, {}, sc.DownloadLimit())
    return asked, behind


def test_lagging_benchmark_is_refetched_once_with_a_short_ttl(monkeypatch):
    assert _bench(monkeypatch, "2026-12-18", "2026-12-21") == ([6, 5 / 60], False)
    assert _bench(monkeypatch, "2026-12-18", "2026-12-18") == ([6, 5 / 60], True)  # Yahoo itself lags: no loop


def test_benchmark_not_refetched_when_level_or_only_one_stock_is_ahead(monkeypatch):
    assert _bench(monkeypatch, "2026-12-21", None) == ([6], False)
    assert _bench(monkeypatch, "2026-12-18", None, ("2026-12-18", "2026-12-18", "2026-12-21")) == ([6], False)


def test_halted_and_new_stocks_do_not_make_the_benchmark_behind(monkeypatch):
    days = ("2026-12-18",) * 20 + ("2026-12-10", "2026-12-17", "2026-12-17", "2026-12-21")
    assert _bench(monkeypatch, "2026-12-18", None, days) == ([6], False)


def test_benchmark_one_day_behind_in_the_same_week_is_degraded(scans, monkeypatch):
    monkeypatch.setattr(sc, "get_price_history", lambda t, **k: _prices("2026-12-15"))  # stocks: the 16th
    scan = sc.get_scan(["A"], {}, "week", WED)
    assert (scan["benchmark"], scan["degraded"]) == ("stale", "benchmark")
    scans["clock"] += 91
    monkeypatch.setattr(sc, "get_price_history", lambda t, **k: _prices())
    assert sc.get_scan(["A"], {}, "week", WED)["degraded"] is None


# --------------------------------------------------------------- refresh

@pytest.fixture
def market(scans, monkeypatch):
    """Downloads per call; `bad` tickers keep an old price, `none` have none."""
    m = {"spy_ok": True, "bad": set(), "none": set(), "pool_calls": 0, "hook": lambda: None}
    old = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=2)

    def pool(tickers, **k):
        m["pool_calls"] += 1
        m["hook"]()
        return {t: None if t in m["none"] else _prices(fetched_at=old if t in m["bad"] else None) for t in tickers}

    m["clock_reads"] = 0

    def clock():
        m["clock_reads"] += 1
        return time.monotonic()

    monkeypatch.setattr(sc, "_clock", clock)
    monkeypatch.setattr(sc, "get_price_histories", pool)
    monkeypatch.setattr(sc, "get_price_history", lambda t, **k: _prices(fetched_at=None if m["spy_ok"] else old))
    return m


def test_refresh_outcomes(market):
    out = sc.refresh(["A", "B", "C"], {})
    assert (out["status"], out["failed"], out["downloaded"], out["total"]) == ("updated", 0, 3, 3)
    market.update(bad={"A"}, none={"B"})
    out = sc.refresh(["A", "B", "C"], {})
    assert (out["status"], out["failed"], out["downloaded"]) == ("partial", 2, 1)
    market.update(bad=set(), none={"B"})  # never had a price: not the refresh's fault
    out = sc.refresh(["A", "B", "C"], {})
    assert (out["status"], out["no_prices"], out["downloaded"]) == ("updated", 1, 2)
    market.update(bad={"A", "B", "C"}, none=set())
    assert sc.refresh(["A", "B", "C"], {})["status"] == "failed"


def test_refresh_stops_after_a_failed_probe_and_keeps_the_scan(scans, market):
    before = sc.get_scan(["A"], {}, "week", WED)
    calls, market["spy_ok"] = market["pool_calls"], False
    assert sc.refresh(["A"], {})["status"] == "failed"
    assert market["pool_calls"] == calls
    after = sc.get_scan(["A"], {}, "week", WED)
    assert after["scanned_at"] == before["scanned_at"] and scans["calls"] == 1


def test_failed_refresh_keeps_a_degraded_scan(scans, market):
    scans["results"] = _results(missing=50)
    sc.get_scan(["A"], {}, "week", WED)
    market["spy_ok"] = False
    sc.refresh(["A"], {})
    sc.get_scan(["A"], {}, "week", WED)
    assert scans["calls"] == 1


def test_simultaneous_refreshes_download_once(scans, market):
    inside, release = threading.Event(), threading.Event()
    market["hook"] = lambda: (inside.set(), release.wait(10))
    outcomes = []
    run = lambda: outcomes.append(sc.refresh(["A"], {}))
    first, second = threading.Thread(target=run), threading.Thread(target=run)
    first.start(); assert inside.wait(10)
    reads = market["clock_reads"]
    second.start()
    while market["clock_reads"] == reads:  # until it has noted when it was asked
        time.sleep(0.001)
    release.set()
    first.join(10); second.join(10)
    assert len(outcomes) == 2 and outcomes[0] == outcomes[1] and market["pool_calls"] == 1


def test_scan_running_during_a_refresh_is_not_stored_for_later(scans, market, monkeypatch):
    inside, release = threading.Event(), threading.Event()

    def slow_scan(*args):
        scans["calls"] += 1
        if scans["calls"] == 1:
            inside.set(); release.wait(10)
            return _results(n=10)  # computed from the prices before the refresh
        return _results(n=20)

    monkeypatch.setattr(sc, "scan_universe", slow_scan)
    old = threading.Thread(target=lambda: sc.get_scan(["A"], {}, "week", WED))
    old.start(); assert inside.wait(10)
    assert sc.refresh(["A"], {})["status"] == "updated"
    release.set(); old.join(10)
    assert len(sc.get_scan(["A"], {}, "week", WED)["results"]) == 20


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
