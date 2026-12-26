"""
Mobile web app (PWA) + read-only JSON API over the same src/ logic the Streamlit
pages use. No screening rule lives here: tables come from screen_tables /
failure / sector_rotation, so the numbers match the desktop pages.

Run from the repo root:  python -m mobile.server  ->  http://localhost:8600
Listens on this computer only. For a phone on USB: adb reverse tcp:8600 tcp:8600
"""
from __future__ import annotations

import argparse
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from src.common import market_index, universe
from src.common.config import load_config
from src.common.data_fetch import get_info, get_price_history
from src.market.overview import build_market_pulse
from src.market.sector_rotation import sector_rotation_rows
from src.market.stage_cycle import build_sector_cycles, build_stage_cycle, classify_stage
from src.trading import scan_cache
from src.trading import indicators as ind
from src.trading.failure import apply_short_filter, fetch_short_info, technical_candidates
from src.trading.price_levels import price_levels
from src.trading.report import scan_universe, stock_detail
from src.trading.screen_tables import UNCLASSIFIED, build_tables, sector_leaders

STATIC = Path(__file__).parent / "static"
TIMEFRAME = "week"
RS_MIN = 89  # same as rs_rating_display_min in pages/2_Trading_Scanner.py (a test compares them)
INDEXES = ("SPY", "QQQ", "IWM", "DIA")
# also keeps a ticker from the URL out of the disk cache's file paths
TICKER_RE = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,9}")

ROW_FIELDS = (
    "ticker", "sector", "last_close", "match_pct", "rs_rating", "breakout", "stage", "vs_wma30_pct", "wma30_slope",
    "wma30_slope_weeks", "mansfield_rs", "mansfield_direction", "support_price", "support_pct", "resistance_price",
    "resistance_pct", "levels_evaluated", "vdu_passed", "vcp_contractions", "patterns", "liquidity_passed",
    "short_ratio", "short_pct_float", "short_date", "short_suspect", "next_earnings", "pct_from_52w_high",
    "rsi_week", "rsi_day",
)


def clean(value: Any) -> Any:
    """JSON-safe copy: NaN/NaT/inf -> None, numpy -> Python, dates -> ISO.
    Series and DataFrames inside a dict are left out."""
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items() if not isinstance(v, (pd.Series, pd.DataFrame))}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


class Job:
    """Runs `fn` in the background and keeps its last result, so a request
    never waits minutes for a download. An expired result is still served
    (state "updating") while the next one is computed."""

    def __init__(self, fn: Callable[[], Any], ttl: Callable[[Any], float], retry_after: float = 60):
        self._fn, self._ttl, self._retry_after = fn, ttl, retry_after
        self._lock = threading.Lock()
        self._running = False
        self._done = 0  # finished runs, good or bad
        self.value: Any = None
        self._expires = 0.0
        self.error: Optional[str] = None

    def get(self, force: bool = False) -> str:
        """"ready" | "updating" (old value available) | "loading" | "error"."""
        with self._lock:
            if not self._running and (force or time.monotonic() >= self._expires):
                self._running = True
                threading.Thread(target=self._run, daemon=True).start()
            if self._running:
                return "loading" if self.value is None else "updating"
            return "error" if self.value is None else "ready"

    def _run(self) -> None:
        value, error, wait = None, None, self._retry_after
        try:
            value = self._fn()
            wait = self._ttl(value)
        except Exception as exc:  # shown to the user; the app must stay up
            error = f"{type(exc).__name__}: {exc}"
        with self._lock:
            if error is None:
                self.value = value
            self.error = error
            self._expires = time.monotonic() + wait
            self._running = False
            self._done += 1


class Service:
    """Everything the API serves, for one config."""

    def __init__(self, cfg: Optional[dict] = None):
        self.cfg = cfg or load_config()
        cache_cfg = self.cfg.get("cache", {})
        sc = self.cfg.get("stage_cycle", {})
        self._market_lock = threading.Lock()  # breadth (~500 tickers) is downloaded once, then shared
        self._refresh_requested = False
        scan_ttl = cache_cfg.get("scan_ttl_minutes", 30) * 60
        degraded_ttl = cache_cfg.get("scan_degraded_ttl_seconds", 90)
        market_ttl = float(sc.get("price_ttl_hours", 0.25)) * 3600
        self.scan = Job(self._load_scan, lambda s: degraded_ttl if s["scan"]["degraded"] else scan_ttl)
        self.short = Job(self._load_short, lambda _: 15 * 60)
        self.sectors = Job(self._load_sectors, lambda _: market_ttl)
        self.market = {t: Job(lambda t=t: self._load_market(t), lambda _: market_ttl) for t in INDEXES}

    # ------------------------------------------------------------ loaders
    def _pool(self) -> list[str]:
        names = universe.load_universe(self.cfg.get("universe_file", "data/universe.csv"))
        return sorted(set(names) | set(market_index.get_broad_market_universe()))

    def _load_scan(self) -> dict:
        pool = self._pool()
        outcome = None
        if self._refresh_requested:
            self._refresh_requested = False
            outcome = scan_cache.refresh(pool, self.cfg)
        scan = scan_cache.get_scan(pool, self.cfg, TIMEFRAME)
        other = self._leaders_cfg().get("other_tickers", {})
        sp500 = market_index.get_sp500_sector_map()
        return {"scan": scan, "tables": build_tables(scan["results"], RS_MIN), "sectors": {**other, **sp500},
                "sector_list_ok": bool(sp500), "refresh": outcome}

    def _load_short(self) -> dict:
        data = self.scan.value
        cands = technical_candidates(data["scan"]["results"], self.cfg)
        need = sorted(set(cands["stage4"]["ticker"]) | set(cands["stage3"]["ticker"]))
        short, failed = fetch_short_info(need, get_info)
        return {"scanned_at": data["scan"]["scanned_at"], "needed": len(need), "failed": failed,
                **{k: apply_short_filter(cands[k], short, self.cfg) for k in ("stage4", "stage3")}}

    def _load_sectors(self) -> dict:
        with self._market_lock:
            cycles = build_sector_cycles(self.cfg)
        rows = []
        for r in sector_rotation_rows(cycles["sectors"], cycles["benchmark_daily"], self.cfg):
            tail = r.pop("rrg_tail")
            r["tail"] = [] if tail is None else [[float(a), float(b)] for a, b in
                                                 zip(tail["rs_ratio"], tail["rs_momentum"])]
            rows.append(clean(r))
        return {"rows": rows, "benchmark": cycles["benchmark"], "benchmark_ok": cycles["benchmark_daily"] is not None}

    def _load_market(self, ticker: str) -> dict:
        with self._market_lock:
            cycle = build_stage_cycle(self.cfg, ticker)
        health = build_market_pulse(self.cfg, [ticker])["market_health"][ticker]
        return {"ticker": ticker, "stage": classify_stage(cycle["trend"]), "trend": clean(cycle["trend"]),
                "breadth": clean(cycle["breadth"]), "divergence": cycle["divergence"],
                "breadth_fresh": cycle["breadth_fresh"], "breadth_n": cycle["breadth_n"], "health": clean(health),
                "bars": bars(cycle["weekly"], (cycle["trend"] or {}).get("wma_series"), rsi_period=self._rsi_period())}

    # ------------------------------------------------------------ helpers
    def _leaders_cfg(self) -> dict:
        return self.cfg.get("trading", {}).get("weekly", {}).get("sector_leaders", {})

    def _rsi_period(self) -> int:
        return int(self.cfg.get("rsi", {}).get("period", 14))

    def rows(self, df: pd.DataFrame) -> list[dict]:
        sectors = self.scan.value["sectors"]
        return [clean({k: {**r, "sector": sectors.get(r["ticker"], UNCLASSIFIED)}.get(k) for k in ROW_FIELDS})
                for r in df.to_dict("records")
                # apply_short_filter returns blank rows when no stock passes
                if isinstance(r.get("ticker"), str)]

    def views(self, detail: dict, daily: Optional[pd.DataFrame]) -> dict:
        """The stock page's weekly and daily chart, each with its own levels."""
        c = self.cfg.get("price_levels", {})
        week, day, per_side = c.get("week", {}), c.get("day", {}), int(c.get("per_side", 3))
        reads = detail["weekly_reads"]
        main = [(reads["levels"] or {}).get(k) for k in ("support", "resistance")]
        weekly = detail["price_history"]
        out = {"week": {
            "bars": bars(weekly, (reads["trend"] or {}).get("wma_series"), rsi_period=self._rsi_period()),
            "levels": clean(price_levels(weekly, week.get("zigzag_pct", 8.0), week.get("merge_pct", 3.0), per_side,
                                         keep=tuple(m["price"] for m in main if m)))}}
        if daily is not None and not daily.empty:
            n, average = int(day.get("bars", 252)), int(day.get("average_days", 50))
            out["day"] = {
                "bars": bars(daily, daily["Close"].rolling(average).mean(), n, self._rsi_period()), "average_days": average,
                "levels": clean(price_levels(daily.tail(n), day.get("zigzag_pct", 5.0), day.get("merge_pct", 1.5),
                                             per_side))}
        return out

    def scan_meta(self) -> dict:
        s = self.scan.value["scan"]
        return clean({
            "scanned_at": s["scanned_at"], "prices_from": s["prices_from"], "prices_to": s["prices_to"],
            "total": len(s["results"]), "missing": s["missing"], "benchmark": s["benchmark"],
            "benchmark_ticker": self.cfg.get("benchmark_ticker", "SPY"), "degraded": s["degraded"],
            "refresh": self.scan.value["refresh"], "rs_min": RS_MIN,
            "rsi": {"period": 14, "high": 70, "low": 30, **self.cfg.get("rsi", {})},
        })


    # ------------------------------------------------------------ payloads (server and mobile.export)
    def scan_payload(self) -> dict:
        data, cfg = self.scan.value, self._leaders_cfg()
        tables = data["tables"]
        names = [s.get("name") for s in self.cfg.get("stage_cycle", {}).get("sectors", [])]
        groups = sector_leaders(tables["match"], data["sectors"], cfg.get("top_n", 5), names)
        return {"meta": self.scan_meta(), "fallback": tables["fallback"], "sector_list_ok": data["sector_list_ok"],
                "stage2": self.rows(tables["stage2"]), "minervini": self.rows(tables["minervini_display"]),
                "minervini_count": len(tables["minervini"]), "match": self.rows(tables["match"]),
                "match_sectors": [{"sector": g["sector"], "total": g["total"],
                                   "tickers": g["leaders"]["ticker"].tolist()} for g in groups]}

    def short_payload(self) -> dict:
        v = self.short.value
        return {"meta": self.scan_meta(), "needed": v["needed"], "failed": v["failed"],
                **{k: {"rows": self.rows(v[k]["table"]), "no_data": v[k]["no_data"],
                       "too_high": len(v[k]["too_high"])} for k in ("stage4", "stage3")}}

    def stock_payload(self, ticker: str, row: pd.DataFrame, limit=None, fundamentals: bool = True) -> Optional[dict]:
        """The stock page; None if the ticker has no prices. `row` = its scan row."""
        scan = self.scan.value["scan"]
        detail = stock_detail(ticker, self.cfg, TIMEFRAME, broad_returns=scan["broad_returns"], limit=limit,
                              fundamentals=fundamentals)
        if detail.get("error"):
            return None
        verdict = build_tables(row, RS_MIN)
        no_bench = scan["benchmark"] == "missing"
        info = detail["info"] or {}
        return {
            "meta": self.scan_meta(), "row": self.rows(row)[0], "fundamentals": fundamentals,
            "name": info.get("longName") or info.get("shortName"),
            # None = can't be evaluated without the benchmark
            "passes": {k: None if no_bench and k != "minervini" else not verdict[k].empty
                       for k in ("stage2", "minervini", "match")},
            "checks": clean(detail["trend_template"]["results"]), "pivot": clean(detail["pivot"]),
            "trend": clean(detail["weekly_reads"]["trend"]),
            "liquidity": clean(detail["stage1_liquidity"]), "entry": clean(detail["stage4_entry_trigger"]),
            "vcp": clean(detail["vcp"]), "canslim": clean(detail["canslim"]),
            "patterns": [k for k, p in detail["patterns"].items() if p.get("found")],
            "week_open": bool(detail["week_open"]), "vdu_week": detail["vdu_week"],
            "views": self.views(detail, get_price_history(ticker, limit=limit)),
        }


def bars(df: Optional[pd.DataFrame], line: Optional[pd.Series], limit: int = 104, rsi_period: int = 14) -> list[list]:
    """[date, open, high, low, close, volume, average line, RSI] per bar, oldest first."""
    if df is None or df.empty:
        return []
    line = pd.Series(dtype=float) if line is None else line
    strength = ind.rsi(df["Close"], rsi_period)
    strength = pd.Series(dtype=float) if strength is None else strength.round(2)
    df = df.tail(limit)
    return [clean([d.strftime("%Y-%m-%d"), *(round(float(r[c]), 4) for c in ("Open", "High", "Low", "Close")), float(r["Volume"]),
                   None if line.get(d) is None else round(float(line.get(d)), 4), strength.get(d)]) for d, r in df.iterrows()]


def create_app(service: Optional[Service] = None, hosts: tuple[str, ...] = ("localhost", "127.0.0.1")) -> Starlette:
    svc = service or Service()

    def reply(state: str, job: Job, build: Callable[[], dict]) -> JSONResponse:
        body = {"state": state, "error": job.error}
        if job.value is not None:
            body.update(build())
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    def scan(request: Request) -> JSONResponse:
        return reply(svc.scan.get(), svc.scan, svc.scan_payload)

    def refresh(request: Request) -> JSONResponse:
        # a custom header can't be sent by another website's plain form or link
        if request.headers.get("x-app") != "mobile":
            return JSONResponse({"error": "forbidden"}, status_code=403)
        svc._refresh_requested = True
        return JSONResponse({"state": svc.scan.get(force=True)})

    def short(request: Request) -> JSONResponse:
        scan_state = svc.scan.get()
        if svc.scan.value is None:
            return JSONResponse({"state": scan_state, "error": svc.scan.error})
        stale = svc.short.value is not None and svc.short.value["scanned_at"] != svc.scan.value["scan"]["scanned_at"]

        return reply(svc.short.get(force=stale), svc.short, svc.short_payload)

    def sectors(request: Request) -> JSONResponse:
        return reply(svc.sectors.get(), svc.sectors, lambda: svc.sectors.value)

    def market(request: Request) -> JSONResponse:
        ticker = request.query_params.get("index", "SPY").upper()
        if ticker not in INDEXES:
            return JSONResponse({"state": "error", "error": "unknown index"}, status_code=404)
        job = svc.market[ticker]
        return reply(job.get(), job, lambda: job.value)

    def stock(request: Request) -> JSONResponse:
        ticker = request.path_params["ticker"].strip().upper()
        if not TICKER_RE.fullmatch(ticker):
            return JSONResponse({"state": "error", "error": "bad_ticker"}, status_code=400)
        state = svc.scan.get()
        if svc.scan.value is None:  # RS Rating needs the whole pool's returns
            return JSONResponse({"state": state, "error": svc.scan.error})
        scan = svc.scan.value["scan"]
        limit = scan_cache.download_limit(svc.cfg)
        row = scan["results"][scan["results"]["ticker"] == ticker]
        if row.empty:
            if scan_cache.price_source_down(ticker, svc.cfg, limit):
                return JSONResponse({"state": "error", "error": "source_down"}, status_code=503)
            row = scan_universe([ticker], svc.cfg, TIMEFRAME, broad_returns=scan["broad_returns"], limit=limit)
        payload = svc.stock_payload(ticker, row, limit)
        if payload is None:
            return JSONResponse({"state": "error", "error": "no_price"}, status_code=404)
        return JSONResponse({"state": "ready", **payload}, headers={"Cache-Control": "no-store"})

    def index(request: Request) -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    def worker(request: Request) -> FileResponse:  # served from / so it covers the whole app
        return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    return Starlette(routes=[
        Route("/", index), Route("/sw.js", worker),
        Route("/api/scan", scan), Route("/api/refresh", refresh, methods=["POST"]), Route("/api/short", short),
        Route("/api/sectors", sectors), Route("/api/market", market), Route("/api/stock/{ticker}", stock),
        Mount("/static", StaticFiles(directory=STATIC)),  # index.html and sw.js use paths relative to /
    ], middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))])


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Mobile stock screener on localhost")
    parser.add_argument("--port", type=int, default=8600)
    args = parser.parse_args()
    service = Service()
    service.scan.get()  # start the first scan now, not on the first visit
    uvicorn.run(create_app(service), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
