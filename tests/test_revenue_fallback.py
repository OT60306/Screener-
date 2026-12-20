"""A missing "Total Revenue" row is replaced by "Operating Revenue" when statements
are read, unless that row means something else for the company."""
import json
import math

import pytest

from src.common import cache
from src.common.data_fetch import get_financial_statements, statement_to_df
from src.trading import canslim
from src.value.financial_flow import margin_trends, piotroski_f_score
from src.value.fundamentals import latest_gross_margin_pct

NAN = float("nan")
TOTAL = [120.0, 110.0, 100.0]
OTHER = {"Net Income": [12.0, 11.0, 8.0], "Gross Profit": [60.0, 50.0, 40.0]}
CHECK = {"Operating Income": [30.0, 25.0, 20.0], "Total Expenses": [90.0, 85.0, 80.0]}  # adds up to TOTAL


def _records(rows):
    return {"index": list(rows), **{year: [v[i] for v in rows.values()] for i, year in enumerate(("2025", "2024", "2023"))}}


def _revenue(rows):
    df = statement_to_df(_records(rows))
    return df.loc["Total Revenue"].tolist() if "Total Revenue" in df.index else None


def test_total_revenue_is_never_overridden():
    rows = {"Total Revenue": TOTAL, "Operating Revenue": [1.0, 2.0, 3.0], **OTHER}
    df = statement_to_df(_records(rows))
    assert list(df.index) == list(rows) and df.loc["Total Revenue"].tolist() == TOTAL


@pytest.mark.parametrize("check", [CHECK, {}], ids=["checked", "bank: nothing to check against"])
def test_operating_revenue_replaces_a_missing_row(check):
    with_total = _records({"Total Revenue": TOTAL, **OTHER, **check})
    without = _records({"Operating Revenue": TOTAL, **OTHER, **check})
    assert margin_trends(without) == margin_trends(with_total)
    assert margin_trends(without)["revenue_growth_pct_by_period"] == [9.1, 10.0]
    assert latest_gross_margin_pct(without) == latest_gross_margin_pct(with_total) == 50.0
    assets = _records({"Total Assets": [100.0, 100.0, 100.0]})
    assert piotroski_f_score(without, assets, []) == piotroski_f_score(with_total, assets, [])


def test_a_row_without_any_value_counts_as_missing():
    assert _revenue({"Total Revenue": [NAN] * 3, "Operating Revenue": TOTAL}) == TOTAL


def test_neither_row_leaves_revenue_unknown():
    records = _records({**OTHER, **CHECK})
    assert _revenue({**OTHER, **CHECK}) is None
    assert margin_trends(records)["revenue_growth_pct_by_period"] is None
    assert latest_gross_margin_pct(records) is None


def test_single_missing_years_are_not_filled_from_the_other_row():
    revenue = _revenue({"Total Revenue": [NAN, 110.0, 100.0], "Operating Revenue": [150.0, 140.0, 130.0]})
    assert math.isnan(revenue[0]) and revenue[1:] == [110.0, 100.0]


def test_years_the_replacement_lacks_stay_missing():
    records = _records({"Operating Revenue": [120.0, 110.0, NAN], **OTHER, **CHECK})
    assert margin_trends(records)["revenue_growth_pct_by_period"] == [9.1]


@pytest.mark.parametrize("operating, used", [
    ([153.0, 142.0, 130.0], False),  # Visa: too high throughout
    ([120.0, 110.0, 114.0], False),  # Vistra: one year off would distort the growth
    ([117.0, 107.5, 98.0], True),  # McDonald's: within the limit
])
def test_operating_revenue_far_from_the_total_is_not_used(operating, used):
    assert _revenue({"Operating Revenue": operating, **OTHER, **CHECK}) == (operating if used else None)


def test_statements_cached_without_the_row_get_it_on_read(net, tmp_path):
    stored = {"income_stmt": _records({"Operating Revenue": TOTAL, **OTHER}), "balance_sheet": [], "cashflow": []}
    cache.set_cached("value/fundamentals", "stmts_AAA", stored)
    income = get_financial_statements("AAA")["income_stmt"]
    assert margin_trends(income)["revenue_growth_pct_by_period"] == [9.1, 10.0]
    on_disk = json.loads(next(tmp_path.rglob("stmts_AAA.json")).read_text())["value"]
    assert on_disk == stored  # still what Yahoo sent


def test_canslim_earnings_growth_does_not_depend_on_it():
    rows = {"Operating Revenue": TOTAL, **OTHER}
    with_row, without = _records(rows), _records(OTHER)
    assert canslim.annual_earnings_growth(with_row) == canslim.annual_earnings_growth(without)
    assert canslim.current_quarterly_earnings_growth(with_row) == canslim.current_quarterly_earnings_growth(without)
