import pandas as pd
import pytest

from src.trading import screen_tables as tb


def _row(ticker, stage=2, mrs=10.0, direction="up", rs=95.0, match=100.0, liquid=True, vdu=False, patterns="-"):
    return {"ticker": ticker, "stage": stage, "mansfield_rs": mrs, "mansfield_direction": direction, "rs_rating": rs,
            "match_pct": match, "liquidity_passed": liquid, "vdu_passed": vdu, "patterns": patterns}


def _error_row(ticker):
    return {"ticker": ticker, "match_pct": None, "rs_rating": None, "error": "no price data", "patterns": "-"}


def _tables(*rows):
    return tb.build_tables(pd.DataFrame(list(rows)), 89)


def _tickers(df):
    return df["ticker"].tolist()


@pytest.mark.parametrize("stage,mrs,direction,passes", [
    (2, 5.0, "up", True),
    (2, 5.0, "down", True),
    (2, -5.0, "up", True),
    (2, -5.0, "down", False),
    (2, -5.0, "flat", False),
    (2, 0.0, "flat", False),
    (2, 5.0, None, True),        # positive, too little history for a direction
    (2, None, None, False),
    (None, 50.0, "up", False),
    (1, 50.0, "up", False),
    (3, 50.0, "up", False),
    (4, 50.0, "up", False),
])
def test_stage2_mansfield_criteria(stage, mrs, direction, passes):
    # alone (object/None columns, as a one-ticker search gives) and in a pool
    row = _row("X", stage, mrs, direction)
    assert (_tickers(_tables(row)["stage2"]) == ["X"]) is passes
    assert ("X" in _tickers(_tables(row, _row("OTHER"))["stage2"])) is passes


def test_stage2_mansfield_order_and_no_rs_rating_filter():
    t = _tables(_row("POS_FALL", mrs=90, direction="down"), _row("NEG_RISE", mrs=-1, direction="up"),
                _row("BOTH_LOW", mrs=3), _row("BOTH_HIGH", mrs=30, rs=10))
    assert _tickers(t["stage2"]) == ["BOTH_HIGH", "BOTH_LOW", "POS_FALL", "NEG_RISE"]


def test_minervini_ranking_is_match_then_vdu_then_patterns():
    t = _tables(_row("D", match=90), _row("C"), _row("B", patterns="Cup, Flat Base"), _row("A", vdu=True),
                _row("LOW_RS", rs=89.0))
    assert _tickers(t["minervini"]) == ["A", "B", "C", "D"]
    assert t["fallback"] is None and _tickers(t["minervini_display"]) == ["A", "B", "C", "D"]


def test_sector_leaders_take_the_top_of_each_sector_by_rs_rating():
    tech = [_row(f"T{i}", rs=90.0 + i, match=100 - i) for i in range(7)]
    match = _tables(*tech, _row("H1", rs=99.5), _row("E1", rs=91), _row("NEW1", rs=99.9), _row("NEW2", rs=99.8),
                    _row("TIE", rs=96.0, mrs=50))["match"]
    sectors = {**{f"T{i}": "Tech" for i in range(7)}, "TIE": "Tech", "H1": "Health", "E1": "Energy"}
    groups = tb.sector_leaders(match, sectors, 5)
    assert [(g["sector"], g["total"]) for g in groups] == [
        ("Tech", 8), ("Health", 1), ("Energy", 1), (tb.UNCLASSIFIED, 2)]
    assert _tickers(groups[0]["leaders"]) == ["TIE", "T6", "T5", "T4", "T3"]
    assert list(groups[0]["leaders"].columns) == list(match.columns)
    assert tb.sector_leaders(match.iloc[:0], sectors, 5) == []


def test_sector_leaders_list_every_sector_with_empty_ones_before_unclassified():
    match = _tables(_row("H1", rs=99), _row("E1", rs=91), _row("E2", rs=92), _row("NEW1", rs=99.9))["match"]
    sectors = {"H1": "Health", "E1": "Energy", "E2": "Energy"}
    groups = tb.sector_leaders(match, sectors, 5, ["Tech", "Health", "Energy", "Utilities"])
    assert [(g["sector"], g["total"]) for g in groups] == [
        ("Energy", 2), ("Health", 1), ("Tech", 0), ("Utilities", 0), (tb.UNCLASSIFIED, 1)]
    assert groups[2]["leaders"].empty and list(groups[2]["leaders"].columns) == list(match.columns)
    no_match = tb.sector_leaders(match.iloc[:0], sectors, 5, ["Tech"])
    assert [(g["sector"], g["total"]) for g in no_match] == [("Tech", 0)]


def test_match_is_intersection_in_minervini_order():
    t = _tables(_row("A", match=80, mrs=99), _row("B", match=100, mrs=1), _row("ONLY1", rs=50), _row("ONLY2", stage=4))
    assert _tickers(t["stage2"])[0] == "A"
    assert _tickers(t["match"]) == ["B", "A"]


def test_match_empty_intersection():
    t = _tables(_row("ONLY1", rs=50), _row("ONLY2", stage=3))
    assert _tickers(t["stage2"]) == ["ONLY1"] and _tickers(t["minervini"]) == ["ONLY2"]
    assert t["match"].empty


def test_rs_fallback_does_not_leak_into_match():
    t = _tables(_row("A", rs=50), _row("B", rs=60))
    assert t["fallback"] == "rs" and len(t["minervini_display"]) == 2
    assert len(t["stage2"]) == 2
    assert t["minervini"].empty and t["match"].empty


def test_liquidity_fallback_does_not_leak_into_any_passing_table():
    t = _tables(_row("A", liquid=False), _row("B", liquid=False, rs=10))
    assert t["fallback"] == "liquidity" and _tickers(t["minervini_display"]) == ["A"]
    assert t["stage2"].empty and t["minervini"].empty and t["match"].empty


def test_liquidity_na_stays_eligible_and_errors_never_pass():
    t = _tables(_row("NA", liquid=None), _row("ILLIQUID", liquid=False), _error_row("BAD"))
    assert _tickers(t["stage2"]) == _tickers(t["minervini"]) == _tickers(t["match"]) == ["NA"]
    only_errors = _tables(_error_row("BAD"))
    assert only_errors["stage2"].empty and only_errors["match"].empty


def test_detail_tickers_union_match_first():
    t = _tables(_row("ONLY2", stage=4), _row("ONLY1", rs=50, mrs=99), _row("BOTH", match=90))
    assert tb.detail_tickers(t) == ["BOTH", "ONLY1", "ONLY2"]
    assert tb.detail_tickers(t, first="ONLY2") == ["ONLY2", "BOTH", "ONLY1"]


def test_benchmark_status():
    from src.trading.screen_tables import benchmark_status
    ok = pd.DataFrame({"stage": [2, 4, None], "mansfield_rs": [1.0, -1.0, None], "mansfield_stale": [False, False, False]})
    assert benchmark_status(ok) is None
    assert benchmark_status(ok.assign(mansfield_rs=None)) == "missing"
    assert benchmark_status(ok.assign(mansfield_stale=[True, True, False])) == "stale"
    assert benchmark_status(ok.assign(mansfield_stale=[True, False, False])) is None
    assert benchmark_status(pd.DataFrame({"ticker": ["X"], "error": ["no price data"]})) is None


def test_sector_leaders_all_sectors_edge_cases():
    match = _tables(_row("H1", rs=99), _row("E1", rs=91))["match"]
    sectors = {"H1": "Health", "E1": "Energy"}
    groups = tb.sector_leaders(match, sectors, 5, ["Energy", " Tech ", "Tech", "", tb.UNCLASSIFIED, "Energy"])
    assert [(g["sector"], g["total"]) for g in groups] == [("Health", 1), ("Energy", 1), ("Tech", 0)]


def test_config_sector_names_line_up():
    """Every sector name other_tickers uses must be one Sector Screening lists,
    or Table 3 would show the same sector twice (one with matches, one "(0)")."""
    from src.common.config import load_config
    cfg = load_config()
    names = {i["name"] for i in cfg["stage_cycle"]["sectors"]}
    assert len(names) == len(cfg["stage_cycle"]["sectors"]) == 11
    other = cfg["trading"]["weekly"]["sector_leaders"].get("other_tickers", {})
    assert set(other.values()) <= names, set(other.values()) - names
