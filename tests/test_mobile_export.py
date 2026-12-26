import json
import re

import pandas as pd
import pytest

from mobile import export, server
from tests.test_mobile_api import POOL, app  # noqa: F401 - fixture

NOW = pd.Timestamp("2026-12-26 01:00", tz="UTC")


@pytest.fixture
def svc(app):  # noqa: F811
    svc = app[1]
    svc.sectors = server.Job(lambda: {"rows": [], "benchmark": "SPY", "benchmark_ok": True}, lambda _: 60)
    svc.market = {t: server.Job(lambda t=t: {"ticker": t, "bars": [[1]]}, lambda _: 60) for t in export.INDEXES}
    return svc


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_site_has_a_file_for_every_request_the_app_makes(svc, tmp_path):
    site = tmp_path / "site"
    counts = export.build(svc, site, NOW)
    assert counts["stocks"] == len(POOL)
    names = {p.relative_to(site / "data").as_posix() for p in (site / "data").rglob("*.json")}
    assert names == {"scan.json", "short.json", "sectors.json", *(f"market-{t}.json" for t in export.INDEXES),
                     *(f"stock/s_{t}.json" for t in POOL)}
    for p in (site / "data").rglob("*.json"):
        body = _load(p)
        assert body["state"] == "ready" and body["generated_at"] == NOW.isoformat()
    assert _load(site / "data" / "scan.json")["stage2"] == svc.scan_payload()["stage2"]
    page = (site / "index.html").read_text(encoding="utf-8")
    assert "data-static" in page and not re.search(r'(href|src)="/', page)  # works below any address
    assert (site / "sw.js").exists() and (site / "static" / "app.js").exists()
    assert "data-static" not in (server.STATIC / "index.html").read_text(encoding="utf-8")


def test_company_data_is_only_asked_for_listed_stocks(svc, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr("src.trading.report.get_info", lambda t: asked.append(t) or {"longName": t})
    export.build(svc, tmp_path / "site", NOW)
    tables = svc.scan.value["tables"]
    assert set(asked) == set(tables["match"]["ticker"]) | set(tables["minervini"]["ticker"])


def test_a_blocked_source_is_not_asked_again_and_again(svc, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr("src.trading.report.get_info", lambda t: asked.append(t))
    monkeypatch.setattr(export, "MAX_FAILURES", 1)
    counts = export.build(svc, tmp_path / "site", NOW)
    assert len(asked) == counts["company_data_failed"] <= 1 and counts["stocks"] == len(POOL)


def test_incomplete_scan_keeps_the_last_good_site(svc, net, tmp_path):
    site = tmp_path / "site"
    export.build(svc, site, NOW)
    before = (site / "data" / "scan.json").read_bytes()
    svc.scan._fn = lambda good=svc.scan.value: {**good, "scan": {**good["scan"], "degraded": "prices"}}
    with pytest.raises(SystemExit, match="scan incomplete"):
        export.build(svc, site)
    assert (site / "data" / "scan.json").read_bytes() == before
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("site")] == ["site"]


def test_a_second_build_replaces_the_first(svc, tmp_path):
    site = tmp_path / "site"
    export.build(svc, site, NOW)
    (site / "data" / "stock" / "s_GONE.json").write_text("{}")
    export.build(svc, site, NOW)
    assert not (site / "data" / "stock" / "s_GONE.json").exists()
    assert not (tmp_path / "site.old").exists()


def test_a_folder_it_did_not_make_is_never_deleted(svc, tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "mine.txt").write_text("keep")
    with pytest.raises(SystemExit, match="not made by this script"):
        export.build(svc, site, NOW)
    assert (site / "mine.txt").read_text() == "keep"
