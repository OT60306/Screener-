import json

import pandas as pd
import pytest

from src.common import cache
from src.common import data_fetch as dfh
from src.trading import scan_cache as sc


@pytest.fixture(autouse=True)
def _no_waiting(net, monkeypatch):
    monkeypatch.setattr(dfh.DownloadLimit, "wait", lambda self, seconds: dfh.time.sleep(seconds))


def _store_old(ticker, close=9.0):
    value = {"Date": ["2026-12-11 00:00:00-05:00"], **{c: [close] for c in ("Open", "High", "Low", "Close", "Volume")}}
    path = cache._path_for("trading", f"price_{ticker}")
    path.write_text(json.dumps({"_cached_at": 0, "value": value}))


POOL = [f"T{i:03d}" for i in range(519)]


@pytest.mark.parametrize("how", ["empty", "raise"])
def test_dead_source_ends_the_batch_and_keeps_old_prices(net, how):
    for t in POOL:
        _store_old(t)
    net["fail"] = lambda t: how
    limit = dfh.DownloadLimit(max_failures=30)
    out = dfh.get_price_histories(POOL, limit=limit)
    assert limit.reason == "failures"
    assert len(net["calls"]) <= 30 + 16  # the streak plus what was already in flight
    assert all(out[t]["Close"].iloc[-1] == 9.0 for t in POOL)


def test_source_failing_partway_keeps_what_was_downloaded(net):
    net["fail"] = lambda t: "empty" if len(net["calls"]) > 200 else None
    limit = dfh.DownloadLimit(max_failures=30)
    out = dfh.get_price_histories(POOL, limit=limit)
    got = sum(d is not None for d in out.values())
    assert limit.reason == "failures" and 180 <= got <= 200
    assert len(net["calls"]) <= 200 + 30 + 16


def test_time_limit_ends_a_crawling_batch(net):
    net["per_call"] = 10.0
    limit = dfh.DownloadLimit(max_seconds=300)
    out = dfh.get_price_histories(POOL, limit=limit)
    assert limit.reason == "time"
    assert 28 <= sum(d is not None for d in out.values()) <= 30 + 16


@pytest.mark.parametrize("how", ["empty", "raise"])
def test_cold_load_with_a_few_bad_tickers_is_not_cut_short(net, how):
    bad = set(POOL[100:105]) | {POOL[-1]}
    net["fail"] = lambda t: how if t in bad else None
    limit = dfh.DownloadLimit()
    out = dfh.get_price_histories(POOL, limit=limit)
    assert limit.reason is None
    assert {t for t in POOL if out[t] is None} == bad


@pytest.mark.parametrize("how,attempts", [("empty", 1), ("raise", 3)])
def test_without_a_limit_every_ticker_is_tried_every_time(net, how, attempts):
    net["fail"] = lambda t: how
    net["per_call"] = 15.0
    for batch in (1, 2):
        dfh.get_price_histories(POOL)
        assert len(net["calls"]) == batch * attempts * len(POOL)
    net["fail"] = lambda t: None
    assert dfh.get_price_history(POOL[0]) is not None


def test_failed_ticker_is_left_alone_for_the_cooldown(net):
    net["fail"] = lambda t: "empty"
    limit = dfh.DownloadLimit(cooldown=dfh.Cooldown(60))
    assert dfh.get_price_history("AAA", limit=limit) is None
    dfh.get_price_history("AAA", limit=limit)
    assert net["calls"] == ["AAA"]
    dfh.get_price_history("BBB", limit=limit)  # others are unaffected
    assert net["calls"] == ["AAA", "BBB"]
    net["now"] += 60
    net["fail"] = lambda t: None
    assert dfh.get_price_history("AAA", limit=limit) is not None


def test_giving_up_on_the_source_covers_every_ticker_until_cooldown_or_reset(net):
    net["fail"] = lambda t: "empty"
    cooldown = dfh.Cooldown(60)
    dfh.get_price_histories(POOL, limit=dfh.DownloadLimit(cooldown=cooldown))
    calls, net["fail"] = len(net["calls"]), lambda t: None
    assert dfh.get_price_history("NEW", limit=dfh.DownloadLimit(cooldown=cooldown)) is None
    assert len(net["calls"]) == calls
    cooldown.clear()
    assert dfh.get_price_history("NEW", limit=dfh.DownloadLimit(cooldown=cooldown)) is not None


@pytest.mark.parametrize("limited, slept", [(False, 1 + 2 + 4), (True, 1 + 2)])
def test_only_unlimited_downloads_wait_after_the_last_attempt(net, limited, slept):
    net["fail"] = lambda t: "raise"
    dfh.get_price_history("AAA", limit=dfh.DownloadLimit() if limited else None)
    assert net["calls"] == ["AAA"] * 3 and net["slept"] == slept


def test_time_limit_also_holds_for_the_rescan_that_follows(net):
    net["per_call"] = 10.0
    cooldown = dfh.Cooldown(60)
    dfh.get_price_histories(POOL, limit=dfh.DownloadLimit(max_seconds=300, cooldown=cooldown))
    calls = len(net["calls"])
    net["per_call"] = 0.0
    dfh.get_price_histories(POOL, limit=dfh.DownloadLimit(cooldown=cooldown))
    assert len(net["calls"]) == calls


@pytest.mark.parametrize("how", ["empty", "raise"])
def test_scan_on_a_dead_source_gives_up_after_three_tickers(net, how):
    net["fail"] = lambda t: how
    limit = dfh.DownloadLimit()
    sc._check_source(tuple(POOL), {}, limit)
    assert limit.reason == "failures" and set(net["calls"]) == {"SPY", "T000", "T001"}
    dfh.get_price_histories(POOL, limit=limit)
    assert set(net["calls"]) == {"SPY", "T000", "T001"}


@pytest.mark.parametrize("bad", [{"SPY"}, {"SPY", "T000"}, {"T000", "T001"}])
def test_scan_is_not_cut_short_by_a_bad_benchmark_or_ticker(net, bad):
    net["fail"] = lambda t: "raise" if t in bad else None
    limit = dfh.DownloadLimit()
    sc._check_source(tuple(POOL), {}, limit)
    out = dfh.get_price_histories(POOL, limit=limit)
    assert limit.reason is None and {t for t in POOL if out[t] is None} == bad - {"SPY"}
