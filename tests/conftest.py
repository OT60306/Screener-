import threading
import zlib
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.common import cache
from src.common import data_fetch as dfh


@pytest.fixture
def net(monkeypatch, tmp_path):
    """A fake yfinance on a fake clock, with an empty disk cache.
    `fail(ticker)` -> None | "empty" | "raise", asked for each price download
    (after it was added to `calls`); `days` = length of the price history."""
    state = {"now": 1000.0, "calls": [], "fail": lambda t: None, "per_call": 0.0, "slept": 0.0, "days": 2}
    lock = threading.Lock()

    class Ticker:
        info = {"sector": "Technology"}
        financials = balance_sheet = cashflow = quarterly_financials = pd.DataFrame()
        news: list = []

        def __init__(self, ticker):
            self.ticker = ticker

        def history(self, period):
            with lock:
                state["calls"].append(self.ticker)
                state["now"] += state["per_call"]
            how = state["fail"](self.ticker)
            if how == "raise":
                raise ConnectionError("down")
            if how == "empty":
                return pd.DataFrame()
            rng = np.random.default_rng(zlib.crc32(self.ticker.encode()))
            idx = pd.bdate_range(end="2026-12-18", periods=state["days"], tz="America/New_York", name="Date")
            close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, len(idx))))
            return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                                 "Volume": rng.integers(1_000_000, 5_000_000, len(idx)).astype(float)}, index=idx)

    def sleep(seconds):
        state["slept"] += seconds

    monkeypatch.setattr(dfh.yf, "Ticker", Ticker)
    monkeypatch.setattr(dfh, "_clock", lambda: state["now"], raising=False)
    # only data_fetch's own reference: the real time.sleep is used by AppTest
    monkeypatch.setattr(dfh, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path)
    return state
