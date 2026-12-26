import numpy as np
import pandas as pd
import pytest

from src.trading import indicators as ind


def test_matches_the_published_14_day_example():
    # StockCharts' worked example for Wilder's RSI(14)
    close = pd.Series([44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433, 46.0826, 45.8931,
                       46.0328, 45.6140, 46.2820, 46.2820, 46.0028, 46.0328, 46.4116, 46.2222, 45.6439])
    assert ind.rsi(close).round(2).tolist() == pytest.approx([70.53, 66.32, 66.55, 69.41, 66.36, 57.97], abs=0.06)


def test_edges():
    assert ind.rsi(pd.Series(range(14))) is None
    assert ind.rsi(pd.Series(np.arange(1.0, 20))).iloc[-1] == 100
    assert ind.rsi(pd.Series(np.arange(20.0, 1, -1))).iloc[-1] == 0
    assert ind.rsi(pd.Series([5.0] * 20)).iloc[-1] == 50
    assert len(ind.rsi(pd.Series([1.0, None, *range(2, 20)]), 14)) == 19 - 14
