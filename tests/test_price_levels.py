import pandas as pd
import pytest

from src.common.config import load_config
from src.trading.price_levels import price_levels


def _df(path):
    """Straight moves between turning points, 5 bars each; High = Low = Close."""
    closes = [path[0]]
    for a, b in zip(path, path[1:]):
        closes += [a + (b - a) * i / 5 for i in range(1, 6)]
    s = pd.Series(closes, index=pd.bdate_range("2026-01-01", periods=len(closes)), dtype=float)
    return pd.DataFrame({"Open": s, "High": s, "Low": s, "Close": s, "Volume": 1.0})


ZIGZAG = [100, 120, 100, 121, 90, 110, 80, 105]  # highs 120, 121, 110; lows 100, 90, 80


def test_close_turning_points_become_one_level_nearest_first():
    out = price_levels(_df(ZIGZAG), 5, 2)
    assert [(lv["price"], lv["turns"]) for lv in out["resistance"]] == [(110, 1), (120.5, 2)]
    assert [lv["price"] for lv in out["support"]] == [100, 90, 80]
    top = out["resistance"][1]
    assert (top["low"], top["high"]) == (120, 121) and top["distance_pct"] == pytest.approx((120.5 / 105 - 1) * 100)


def test_kept_level_survives_the_limit_with_its_exact_price():
    out = price_levels(_df(ZIGZAG), 5, 2, per_side=1, keep=(80, 121, None))
    assert [(lv["price"], lv["main"]) for lv in out["support"]] == [(100, False), (80, True)]
    assert [(lv["price"], lv["main"]) for lv in out["resistance"]] == [(110, False), (121, True)]


def test_a_group_never_spans_more_than_the_limit():
    out = price_levels(_df([90, 100, 80, 101.5, 80, 103, 80, 95]), 5, 2)
    assert [(lv["low"], lv["high"]) for lv in out["resistance"]] == [(100, 101.5), (103, 103)]


def test_nothing_to_find():
    assert price_levels(None, 5, 2) is None
    assert price_levels(_df([100, 101]), 5, 2) == {"support": [], "resistance": []}
    assert price_levels(_df([100, 0]), 5, 2) is None


def test_weekly_reversal_matches_the_scan_tables():
    cfg = load_config()
    assert cfg["price_levels"]["week"]["zigzag_pct"] == cfg["trading"]["weekly"]["support_resistance"]["zigzag_pct_threshold"]
