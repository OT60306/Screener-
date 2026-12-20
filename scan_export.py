#!/usr/bin/env python3
"""Scheduled export for external automation (e.g. a Claude coworker reading
results without needing this computer on — see .github/workflows/daily-scan.yml,
which runs this on a cron schedule on GitHub's own runners and commits the
output back to the repo).

Runs the Trading Scanner (System A pattern detection) and the Health
Scorecard leaderboard across the curated watchlist (data/universe.csv — NOT
the full S&P 500 + NASDAQ 100 broad-market pool the interactive app uses for
its own leaderboard, since that's by far the most network-heavy scan in the
app and isn't something to run unattended on a schedule against yfinance)
and writes one combined JSON file any HTTP client can fetch — e.g.
https://raw.githubusercontent.com/<owner>/<repo>/main/data/exports/latest_scan.json

If too much data is missing (config.yaml's `export` limits) nothing is written:
the previous file stays, the reason goes to stderr and the exit code is 1, so
the workflow's commit step doesn't run.

CLI: python scan_export.py [--universe path] [--output path.json]
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.common.cache import get_cached_even_if_stale
from src.common.config import load_config
from src.common.data_fetch import get_price_histories
from src.common.universe import load_universe
from src.trading import report
from src.value.report import scan_leaderboard


def missing_fundamentals(tickers: list[str]) -> dict[str, list[str]]:
    """Tickers without each Health Score input. A score is re-weighted over
    whatever is left, so a missing input changes it without making it null.
    Reads only what the scan left in the cache: nothing is downloaded, so a
    ticker can't look complete here after the scan went without it."""
    missing = {"income statement": [], "balance sheet": [], "cash flow": [], "info": []}
    for t in tickers:
        stmts = get_cached_even_if_stale("value/fundamentals", f"stmts_{t}") or {}
        info = get_cached_even_if_stale("value/fundamentals", f"info_{t}") or {}
        found = (stmts.get("income_stmt"), stmts.get("balance_sheet"), stmts.get("cashflow"), info.get("marketCap"))
        for kind, value in zip(missing, found):
            if not value:
                missing[kind].append(t)
    return missing


def data_problems(
    trading: pd.DataFrame, health: pd.DataFrame, broad: list[str], broad_returns: dict[str, float], cfg: dict
) -> list[str]:
    """Why the scan is too incomplete to publish; empty = fine. `health` has
    every watchlist ticker, not just the leaderboard's top ones."""
    limits = cfg.get("export", {})
    if trading.empty:
        return ["the watchlist is empty"]
    problems = []

    priced = trading[trading["match_pct"].notna()]
    no_price = trading.loc[trading["match_pct"].isna(), "ticker"].tolist()
    if len(no_price) / len(trading) * 100 > limits.get("max_missing_price_pct", 10):
        problems.append(f"no price data for {len(no_price)} of {len(trading)} watchlist tickers: {', '.join(no_price)}")

    if len(broad) < limits.get("min_rs_universe", 450):
        problems.append(f"the broad market list has only {len(broad)} tickers (constituent download failed?)")
    unranked = [t for t in broad if t not in broad_returns]
    if len(unranked) > len(broad) * limits.get("max_unranked_pct", 5) / 100:
        problems.append(f"only {len(broad) - len(unranked)} of {len(broad)} broad market tickers are in the RS ranking")

    # The RS line needs the benchmark's prices, so without them no row has one.
    # market_health_match_pct can't tell: 0 is also a real bear-market reading.
    if len(priced) and priced["vcp_rs_line_new_high"].isna().all():
        problems.append(f"no usable price data for the benchmark {cfg.get('benchmark_ticker', 'SPY')}")

    no_score = health.loc[health["health_score"].isna(), "ticker"].tolist()
    for kind, missing in {"Health Score": no_score, **missing_fundamentals(health["ticker"].tolist())}.items():
        if len(missing) / len(health) * 100 > limits.get("max_missing_health_pct", 25):
            problems.append(f"no {kind} for {len(missing)} of {len(health)} watchlist tickers: {', '.join(missing)}")
    return problems


def write_atomic(path: Path, text: str) -> None:
    """The file at `path` is either the old one or the complete new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--universe", default=None, help="Path to ticker CSV (defaults to config.yaml's universe_file)")
    parser.add_argument("--output", default="data/exports/latest_scan.json", help="Path to write the combined JSON export")
    args = parser.parse_args()

    cfg = load_config()
    universe_path = args.universe or cfg.get("universe_file", "data/universe.csv")
    tickers = load_universe(universe_path)

    print(f"Scanning {len(tickers)} tickers (watchlist: {universe_path})...")

    # The same two steps, in the same order, scan_universe would do by itself;
    # done here to see how many broad market tickers the RS ranking really got
    price_data = get_price_histories(tickers)
    broad = report.get_broad_market_universe()
    broad_returns = report._weighted_returns_for(broad)
    trading = report.scan_universe(tickers, cfg, price_data=price_data, broad_returns=broad_returns)
    trading_records = trading.to_dict(orient="records")

    # Every ticker's score is needed for the check; the export keeps the top ones
    value_cfg = cfg.get("value", {})
    health = scan_leaderboard(tickers, {**cfg, "value": {**value_cfg, "top_leaderboard_size": len(tickers)}})
    leaderboard_records = health.head(value_cfg.get("top_leaderboard_size", 15)).to_dict(orient="records")

    problems = data_problems(trading, health, broad, broad_returns, cfg)
    if problems:
        sys.exit(f"Scan refused, {args.output} not written:\n" + "\n".join(f"- {p}" for p in problems))

    partial = int((health["coverage_pct"] < 100).sum())
    if partial:
        print(f"WARNING: Health Score uses only part of its inputs for {partial} of {len(health)} watchlist tickers "
              "(coverage_pct below 100)", file=sys.stderr)

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "universe_file": universe_path,
        "ticker_count": len(tickers),
        "trading_scan": trading_records,
        "health_leaderboard": leaderboard_records,
    }

    out_path = Path(args.output)
    write_atomic(out_path, json.dumps(output, indent=2, default=str))
    print(f"Wrote {len(trading_records)} trading-scan rows + {len(leaderboard_records)} leaderboard rows to {out_path}")


if __name__ == "__main__":
    main()
