import asyncio
import json
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mobile import server
from src.common import market_index, universe
from src.trading import report
from src.trading import scan_cache as sc
from src.trading.screen_tables import build_tables

POOL = [f"T{i:02d}" for i in range(25)]
REPO = Path(__file__).resolve().parents[1]


def call(app, path, method="GET", headers=(), host="localhost"):
    """One request straight into the ASGI app: (status, parsed body or text)."""
    path, _, query = path.partition("?")
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
             "raw_path": path.encode(), "query_string": query.encode(), "root_path": "", "scheme": "http",
             "headers": [(b"host", host.encode()), *((k.encode(), v.encode()) for k, v in headers)],
             "client": ("127.0.0.1", 1), "server": ("localhost", 8600)}
    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode()
    try:
        return sent[0]["status"], json.loads(body)
    except ValueError:
        return sent[0]["status"], body


def poll(app, path):
    for _ in range(600):
        status, body = call(app, path)
        if body["state"] in ("ready", "error"):
            return status, body
        time.sleep(0.05)
    raise AssertionError(f"{path} never finished")


@pytest.fixture
def app(net, monkeypatch):
    net["days"] = 300
    monkeypatch.setattr(universe, "load_universe", lambda path: POOL[:5])
    for module in (market_index, report):
        monkeypatch.setattr(module, "get_broad_market_universe", lambda: POOL)
    monkeypatch.setattr(market_index, "get_sp500_sector_map", lambda: {t: "Energy" for t in POOL[:20]})
    monkeypatch.setattr(sc, "_last_refresh", None)
    monkeypatch.setattr(sc, "_degraded_scans", {})
    sc._cooldown.clear()
    sc._cached_scan.clear()
    svc = server.Service()
    yield server.create_app(svc), svc
    sc._cooldown.clear()
    sc._cached_scan.clear()


def test_rs_minimum_is_the_streamlit_pages():
    page = (REPO / "pages" / "2_Trading_Scanner.py").read_text(encoding="utf-8")
    assert int(re.search(r"^rs_rating_display_min = (\d+)$", page, re.M)[1]) == server.RS_MIN


def test_clean_leaves_only_json_values():
    raw = {"nan": float("nan"), "inf": np.inf, "np": np.float64(1.5), "flag": np.bool_(True), "nat": pd.NaT,
           "day": pd.Timestamp("2026-12-18"), "list": (np.int64(1), None), "series": pd.Series([1])}
    assert json.loads(json.dumps(server.clean(raw), allow_nan=False)) == {
        "nan": None, "inf": None, "np": 1.5, "flag": True, "nat": None, "day": "2026-12-18T00:00:00", "list": [1, None]}


def test_scan_serves_the_same_tables_as_the_page(app):
    app, svc = app
    status, first = call(app, "/api/scan")
    assert status == 200 and first["state"] == "loading"
    _, body = poll(app, "/api/scan")
    tables = build_tables(svc.scan.value["scan"]["results"], server.RS_MIN)
    for key, source in (("stage2", "stage2"), ("minervini", "minervini_display"), ("match", "match")):
        assert [r["ticker"] for r in body[key]] == tables[source]["ticker"].tolist()
    assert body["stage2"] and body["meta"]["total"] == 25
    assert {r["sector"] for r in body["stage2"]} <= {"Energy", "Unclassified"}


def test_stock_detail_and_a_ticker_outside_the_pool(app):
    app, svc = app
    assert call(app, "/api/stock/T01")[1]["state"] == "loading"  # no scan yet: never blocks on it
    poll(app, "/api/scan")
    for ticker in ("T01", "zzz"):
        status, body = call(app, f"/api/stock/{ticker}")
        assert status == 200 and body["row"]["ticker"] == ticker.upper()
        assert len(body["checks"]) == 8 and all(len(v["bars"][-1]) == 8 for v in body["views"].values())
        assert set(body["views"]) == {"week", "day"}
        for key in ("week", "day"):  # the card and the chart show the same RSI
            assert body["row"][f"rsi_{key}"] == pytest.approx(body["views"][key]["bars"][-1][7], abs=0.01)
        shown = body["views"]["week"]["levels"]
        for side in ("support", "resistance"):  # the scan card and the stock page show the same number
            main = [lv["price"] for lv in shown[side] if lv["main"]]
            assert main == ([] if body["row"][f"{side}_price"] is None else [body["row"][f"{side}_price"]])


@pytest.mark.parametrize("ticker", ["..", "A/B", "A%00", "TOOLONGTICKER", "<b>"])
def test_bad_tickers_are_refused_without_a_download(app, net, ticker):
    app, _ = app
    poll(app, "/api/scan")
    net["calls"].clear()
    assert call(app, f"/api/stock/{ticker}")[0] in (400, 404)
    assert net["calls"] == []


def test_unknown_ticker_says_no_price(app, net):
    app, _ = app
    poll(app, "/api/scan")
    net["fail"] = lambda t: "empty" if t == "NOPE" else None
    assert call(app, "/api/stock/NOPE") == (404, {"state": "error", "error": "no_price"})


def test_short_lists_leave_out_stocks_without_short_data(app):
    app, svc = app
    _, body = poll(app, "/api/short")
    assert body["state"] == "ready"
    assert body["stage4"]["rows"] == [] and body["stage3"]["rows"] == []
    assert len(body["stage4"]["no_data"]) + len(body["stage3"]["no_data"]) == body["needed"]


def test_refresh_needs_the_apps_header(app, net):
    app, _ = app
    poll(app, "/api/scan")
    assert call(app, "/api/refresh", "POST")[0] == 403
    assert call(app, "/api/refresh")[0] == 405
    net["calls"].clear()
    assert call(app, "/api/refresh", "POST", [("x-app", "mobile")])[1]["state"] == "updating"
    _, body = poll(app, "/api/scan")
    assert body["meta"]["refresh"]["status"] == "updated" and "SPY" in net["calls"]


def test_other_hosts_are_refused(app):
    app, _ = app
    assert call(app, "/", host="evil.example")[0] == 400
    assert call(app, "/api/market?index=../x")[0] == 404


def test_job_keeps_the_old_value_when_a_reload_fails():
    results = iter([1])
    job = server.Job(lambda: next(results), lambda _: 0, retry_after=60)

    def wait(runs):
        while job._done < runs:
            time.sleep(0.01)

    assert job.get() == "loading"
    wait(1)
    assert job.get() == "updating" and job.value == 1
    wait(2)
    assert job.get() == "ready" and job.value == 1 and "StopIteration" in job.error


def test_shell_files_are_served_and_prices_are_not_cached(app):
    app, _ = app
    for path in ("/", "/sw.js", "/static/app.js", "/static/style.css", "/static/manifest.webmanifest", "/static/icon.svg"):
        assert call(app, path)[0] == 200
    assert '/api/' in (server.STATIC / "sw.js").read_text(encoding="utf-8")
