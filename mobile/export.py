"""
Builds the mobile app as plain files (no server, no login): the same pages plus
ready-made JSON for every scanned stock.

  python -m mobile.export                 -> mobile/site/
  python -m http.server 8601 --bind 127.0.0.1 -d mobile/site   (to look at it)

If the scan is incomplete nothing is replaced: the last good site stays and the
exit code is 1.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

import pandas as pd

from mobile.server import INDEXES, STATIC, Service

SITE = Path(__file__).parent / "site"
MARKER = "built-by-mobile-export"  # only a folder holding this file is ever deleted
MAX_FAILURES = 5  # company data missing for this many stocks in a row = the source is blocking us


def problems(svc: Service) -> list[str]:
    scan = svc.scan.value["scan"]
    out = []
    if scan["degraded"]:
        out.append(f"scan incomplete ({scan['degraded']}): {len(scan['missing'])} of {len(scan['results'])} "
                   f"tickers without prices, benchmark {scan['benchmark'] or 'ok'}")
    if not svc.scan.value["sector_list_ok"]:
        out.append("the S&P 500 sector list is unavailable")
    if not svc.sectors.value["benchmark_ok"]:
        out.append("no benchmark prices for the sector page")
    out += [f"no prices for {t}" for t in INDEXES if not svc.market[t].value["bars"]]
    return out


def write_site(svc: Service, folder: Path, generated_at: str) -> dict:
    """Writes the whole site into the empty `folder`; returns counts."""
    (folder / MARKER).write_text(generated_at)
    shutil.copytree(STATIC, folder / "static", ignore=shutil.ignore_patterns("index.html", "sw.js"))
    shutil.copy(STATIC / "sw.js", folder / "sw.js")
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<html lang="th">' in page
    (folder / "index.html").write_text(page.replace('<html lang="th">', '<html lang="th" data-static>'), encoding="utf-8")
    (folder / "data" / "stock").mkdir(parents=True)

    def put(name: str, payload: dict) -> None:
        text = json.dumps({"state": "ready", "error": None, "generated_at": generated_at, **payload},
                          ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        (folder / "data" / f"{name}.json").write_text(text, encoding="utf-8")

    put("scan", svc.scan_payload())
    put("short", svc.short_payload())
    put("sectors", svc.sectors.value)
    for t in INDEXES:
        put(f"market-{t}", svc.market[t].value)

    results, tables = svc.scan.value["scan"]["results"], svc.scan.value["tables"]
    wanted = set(tables["match"]["ticker"]) | set(tables["minervini"]["ticker"])
    short, meta = svc.short.value, {k: len(tables[k]) for k in ("stage2", "minervini", "match")}
    counts = {**meta, "stage4": len(svc.short_payload()["stage4"]["rows"]), "short_asked": short["needed"],
              "short_failed": short["failed"], "stocks": 0, "with_company_data": 0, "company_data_failed": 0}
    failures = 0
    # the wanted ones first, so a blocked source is noticed before the long part
    for ticker in sorted(results["ticker"], key=lambda t: (t not in wanted, t)):
        ask = ticker in wanted and failures < MAX_FAILURES
        payload = svc.stock_payload(ticker, results[results["ticker"] == ticker], fundamentals=ask)
        if payload is None:
            continue
        if ask:
            ok = payload["name"] is not None
            failures = 0 if ok else failures + 1
            counts["with_company_data" if ok else "company_data_failed"] += 1
        put(f"stock/s_{ticker}", payload)  # "s_": CON.json and the like can't exist on Windows
        counts["stocks"] += 1
    return counts


def _remove(folder: Path) -> None:
    if folder.exists():
        if not (folder / MARKER).exists():
            raise SystemExit(f"{folder} was not made by this script; not deleting it")
        shutil.rmtree(folder)


def swap_in(new: Path, site: Path) -> None:
    """Replaces `site` with the finished `new`; `site` is never half-written."""
    old = site.with_name(site.name + ".old")
    _remove(old)
    if site.exists():
        if not (site / MARKER).exists():
            raise SystemExit(f"{site} was not made by this script; not replacing it")
        site.rename(old)
    new.rename(site)
    _remove(old)


def build(svc: Service, site: Path = SITE, now: Optional[pd.Timestamp] = None) -> dict:
    for job in (svc.scan, svc.short, svc.sectors, *svc.market.values()):
        job._run()  # in order, right here: no request is waiting
        if job.value is None:
            raise SystemExit(f"Site not replaced: {job.error}")
    bad = problems(svc)
    if bad:
        raise SystemExit("Site not replaced:\n" + "\n".join(f"- {b}" for b in bad))
    new = site.with_name(site.name + ".new")
    _remove(new)
    new.mkdir(parents=True)
    counts = write_site(svc, new, (now or pd.Timestamp.now(tz="UTC")).isoformat())
    swap_in(new, site)
    return counts


if __name__ == "__main__":
    started = time.time()
    done = build(Service())
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file()) / 1e6
    print(f"{SITE}: {done}, {size:.1f} MB, {time.time() - started:.0f} s", file=sys.stderr)
