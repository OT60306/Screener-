import json
import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.common import data_fetch as dfh
from src.common.config import load_config
from src.common import market_index, universe
from src.trading import report
from src.trading import scan_cache as sc

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "2_Trading_Scanner.py")
POOL = [f"T{i:02d}" for i in range(25)]


@pytest.fixture
def page(net, monkeypatch, tmp_path):
    """The real page on a loaded 25-ticker pool whose prices are 2 hours old."""
    net["days"] = 300
    monkeypatch.setattr(universe, "load_universe", lambda path: POOL[:5])
    for module in (market_index, report):
        monkeypatch.setattr(module, "get_broad_market_universe", lambda: POOL)
    monkeypatch.setattr(sc, "_last_refresh", None)
    monkeypatch.setattr(sc, "_degraded_scans", {})
    sc._cooldown.clear()
    sc._cached_scan.clear()
    at = AppTest.from_file(PAGE, default_timeout=120).run()
    assert not at.exception and set(net["calls"]) == {"SPY", *POOL}
    for f in tmp_path.rglob("price_*.json"):
        f.write_text(json.dumps({**json.loads(f.read_text()), "_cached_at": time.time() - 2 * 3600}))
    sc._cached_scan.clear()
    at.run()
    net["calls"].clear()
    yield at
    sc._cooldown.clear()
    sc._cached_scan.clear()


def _refresh(at):
    next(b for b in at.button if b.label == "Refresh data").click().run()
    assert not at.exception


def _texts(elements):
    return " | ".join(e.value for e in elements)


def _prices_caption(at):
    return next(c.value for c in at.caption if c.value.startswith("Prices downloaded")).split(" · ")[0]


def test_refresh_that_worked_says_so_once(net, page):
    before = _prices_caption(page)
    _refresh(page)
    assert "Prices updated: 25 of 25 tickers downloaded." in _texts(page.success)
    assert not page.error and _prices_caption(page) != before
    page.run()
    assert "Prices updated" not in _texts(page.success)


def test_partial_refresh_counts_the_failures_until_a_refresh_works(net, page):
    net["fail"] = lambda t: "empty" if t in POOL[:3] else None
    _refresh(page)
    assert "Prices partly updated: 3 of 25 tickers could not be downloaded" in _texts(page.warning)
    page.run()
    assert "Prices partly updated" in _texts(page.warning)
    net["fail"] = lambda t: None
    _refresh(page)
    assert "Prices partly updated" not in _texts(page.warning)
    assert "Prices updated: 3 of 25 tickers downloaded; 22 were already recent." in _texts(page.success)


def test_failed_refresh_keeps_the_tables_and_shows_their_age(net, page):
    before, tables = _prices_caption(page), [s.value for s in page.subheader]
    net["fail"] = lambda t: "empty"
    _refresh(page)
    shown = before.removeprefix("Prices downloaded ")
    assert f"Refresh failed: prices could not be downloaded. Showing prices from {shown}." in _texts(page.error)
    assert set(net["calls"]) == {"SPY"}
    assert _prices_caption(page) == before and [s.value for s in page.subheader] == tables


def test_search_during_the_cooldown_blames_the_source_then_recovers(net, page):
    net["fail"] = lambda t: "empty"
    _refresh(page)
    net["calls"].clear()
    page.text_input[0].set_value("REAL").run()
    assert "price source is unavailable" in _texts(page.warning) and "check the ticker" not in _texts(page.warning)
    assert net["calls"] == []
    net["fail"] = lambda t: None
    net["now"] += 61
    page.run()
    assert net["calls"] == ["SPY", "REAL"] and "REAL" in _texts(page.markdown) and "unavailable" not in _texts(page.warning)


def test_search_that_finds_the_source_down_blames_the_source(net, page):
    net["fail"] = lambda t: "empty"
    page.text_input[0].set_value("REAL").run()
    assert "price source is unavailable" in _texts(page.warning)
    assert net["calls"] == ["SPY"]  # the searched ticker isn't tried on a dead source


def test_search_for_a_wrong_symbol_still_says_check_it(net, page):
    net["fail"] = lambda t: "empty" if t == "WRONG" else None
    page.text_input[0].set_value("WRONG").run()
    page.run()
    assert 'Could not find price data for "WRONG"' in _texts(page.warning)
    assert net["calls"] == ["SPY", "WRONG"]  # not asked for again on the next click


def test_the_pages_cooldown_does_not_reach_other_callers(net, page):
    net["fail"] = lambda t: "empty"
    _refresh(page)
    assert sc._cooldown.source_down()
    net["fail"] = lambda t: None
    assert dfh.get_price_history("REAL") is not None
    assert dfh.get_price_histories(["OTHER"])["OTHER"] is not None


def test_permanently_bad_symbol_does_not_make_the_refresh_partial(net, page, tmp_path):
    next(tmp_path.rglob("price_T03.json")).unlink()
    net["fail"] = lambda t: "empty" if t == "T03" else None
    _refresh(page)
    assert ("Prices updated: 24 of 25 tickers downloaded; 1 had no prices before and still have none."
            in _texts(page.success))
    assert "partly" not in _texts(page.warning)


def test_spy_a_day_behind_is_flagged(net, page, tmp_path):
    path = next(tmp_path.rglob("price_SPY.json"))
    stored = json.loads(path.read_text())
    stored["value"] = {k: v[:-1] for k, v in stored["value"].items()}
    path.write_text(json.dumps(stored))
    sc._cached_scan.clear()
    net["fail"] = lambda t: "empty"  # so the refetch can't catch it up
    page.run()
    assert "SPY prices end before the stocks' do" in _texts(page.warning)
    calls = list(net["calls"])
    page.run()
    assert "SPY prices end before the stocks' do" in _texts(page.warning) and net["calls"] == calls == ["SPY"]


def test_no_prices_at_all_is_not_an_empty_result(net, page, tmp_path):
    for f in tmp_path.rglob("price_*.json"):
        f.unlink()
    sc._cached_scan.clear()
    net["fail"] = lambda t: "empty"
    page.run()
    assert not page.exception
    assert _texts(page.info).count("Not evaluated — no price data.") == 3
    assert "No tickers currently pass" not in _texts(page.info) + _texts(page.warning)


@pytest.mark.parametrize("sector_map_works", [True, False])
def test_match_is_split_by_sector(net, page, monkeypatch, sector_map_works):
    everything_matches = lambda results, rs_min: {
        "stage2": results, "minervini": results, "match": results, "minervini_display": results, "fallback": None}
    monkeypatch.setattr("src.trading.screen_tables.build_tables", everything_matches)
    mapping = {t: "Energy" if i < 8 else "Utilities" for i, t in enumerate(POOL[:10])} if sector_map_works else {}
    monkeypatch.setattr(market_index, "get_sp500_sector_map", lambda: mapping)
    page.run()
    assert not page.exception
    headings = [m.value for m in page.markdown if m.value.startswith("#####")]
    tables = [d.value["Ticker"].tolist() for d in page.dataframe][2:]
    if sector_map_works:
        empty = [f"##### {i['name']} (0)" for i in load_config()["stage_cycle"]["sectors"]
                 if i["name"] not in ("Energy", "Utilities")]
        assert headings == ["##### Energy (top 5 of 8)", "##### Utilities (2)", *empty,
                            "##### Unclassified (top 5 of 15)"]
        assert len(empty) == 9
        assert _texts(page.caption).count("No stock in this sector passes both tables right now.") == 9
        assert [len(t) for t in tables] == [5, 2, 5]
        assert set(tables[0]) <= set(POOL[:8]) and set(tables[1]) == set(POOL[8:10])
    else:
        assert headings == [] and [sorted(t) for t in tables] == [POOL]
        assert "sector list is unavailable" in _texts(page.warning)
