"""
Filter/rank/intersection logic for the Trading Scanner's three tables, as pure
functions on scan_universe(..., timeframe="week") output:

1. Stage 2 + Mansfield — cycle stage 2 and Mansfield RS positive or rising
2. Minervini — RS Rating above a minimum, ranked by Match % > VDU > patterns
3. Match — tickers that pass both, shown as the leaders of each sector

All three start from the same liquidity-eligible rows. Table 2 alone has a
display fallback when nothing passes; it never feeds Table 3.
"""
from __future__ import annotations

import pandas as pd


def _numeric(df: pd.DataFrame, col: str) -> pd.Series:
    """Column as floats with None/missing -> NaN, so comparisons are False."""
    if col not in df.columns:
        return pd.Series(float("nan"), index=df.index)
    return pd.to_numeric(df[col], errors="coerce")


def _pattern_count(patterns_str) -> int:
    if not patterns_str or patterns_str == "-":
        return 0
    return len(str(patterns_str).split(","))


def liquidity_eligible(results: pd.DataFrame) -> pd.DataFrame:
    """Drops rows that failed Stage 1 liquidity; n/a is let through."""
    if "liquidity_passed" not in results.columns:
        return results
    return results[results["liquidity_passed"] != False]  # noqa: E712 — None/NaN must stay


def rank_minervini(df: pd.DataFrame) -> pd.DataFrame:
    """Ranks by Match % > VDU (pass beats fail beats n/a) > number of patterns
    detected, each descending — ties within a level fall through to the next,
    via a stable sort so any remaining ties keep the scanner's own original
    order."""
    df = df.copy()
    vdu_rank = df["vdu_passed"].map({True: 1, False: 0}) if "vdu_passed" in df.columns else 0
    df["_vdu_rank"] = vdu_rank.fillna(-1) if hasattr(vdu_rank, "fillna") else vdu_rank
    df["_pattern_rank"] = df["patterns"].map(_pattern_count) if "patterns" in df.columns else 0
    ranked = df.sort_values(
        ["match_pct", "_vdu_rank", "_pattern_rank"],
        ascending=[False, False, False],
        na_position="last",
        kind="mergesort",
    )
    return ranked.drop(columns=["_vdu_rank", "_pattern_rank"])


def stage2_mansfield(eligible: pd.DataFrame) -> pd.DataFrame:
    """Stage 2 and (Mansfield RS > 0 or its line rising); n/a never passes.
    Positive-and-rising first, then Mansfield RS descending."""
    mrs = _numeric(eligible, "mansfield_rs")
    positive = mrs > 0
    rising = (eligible["mansfield_direction"] == "up") if "mansfield_direction" in eligible.columns else positive & False
    passed = (_numeric(eligible, "stage") == 2) & (positive | rising)
    order = pd.DataFrame({"both": positive & rising, "mrs": mrs})[passed]
    order = order.sort_values(["both", "mrs"], ascending=[False, False], kind="mergesort")
    return eligible.loc[order.index]


def minervini(eligible: pd.DataFrame, rs_min: float) -> pd.DataFrame:
    return rank_minervini(eligible[_numeric(eligible, "rs_rating") > rs_min])


def benchmark_status(results: pd.DataFrame) -> str | None:
    """Whether the benchmark behind Mansfield RS is usable across the pool:
    "missing" = no ticker that has a stage got a value, "stale" = most values
    stop before the stock's own latest week, None = fine."""
    has_stage = _numeric(results, "stage").notna()
    has_mrs = _numeric(results, "mansfield_rs").notna()
    if has_stage.any() and not has_mrs.any():
        return "missing"
    if has_mrs.any() and "mansfield_stale" in results.columns:
        if (results.loc[has_mrs, "mansfield_stale"] == True).mean() > 0.5:  # noqa: E712 — object column
            return "stale"
    return None


def build_tables(results: pd.DataFrame, rs_min: float) -> dict:
    """{"stage2", "minervini", "match"}: rows that truly pass each table.
    "minervini_display" is what Table 2 shows — the same rows, or a fallback
    list when there are none, with "fallback" saying which gate came up empty
    ("liquidity" | "rs" | None)."""
    results = results.reset_index(drop=True)
    eligible = liquidity_eligible(results)
    stage2, passing = stage2_mansfield(eligible), minervini(eligible, rs_min)

    display, fallback = passing, None
    if passing.empty:
        fallback = "liquidity" if eligible.empty else "rs"
        pool = results if eligible.empty else eligible
        display = minervini(pool, rs_min)
        if display.empty:
            display = rank_minervini(pool)
    return {
        "stage2": stage2,
        "minervini": passing,
        "match": passing[passing["ticker"].isin(stage2["ticker"])],
        "minervini_display": display,
        "fallback": fallback,
    }


UNCLASSIFIED = "Unclassified"


def sector_leaders(match: pd.DataFrame, sectors: dict[str, str], top_n: int,
                   all_sectors: list[str] | None = None) -> list[dict]:
    """Table 3's sub-tables: [{"sector", "total", "leaders"}], where leaders =
    the sector's `top_n` matches by RS Rating, then Mansfield RS. Sectors with
    the most matches first (ties: the stronger top stock); then every sector in
    `all_sectors` that has no match (total 0, empty leaders), in that order;
    tickers without a known sector go last, as "Unclassified"."""
    ranked = match.assign(
        _sector=match["ticker"].map(sectors).fillna(UNCLASSIFIED),
        _rs=_numeric(match, "rs_rating"), _mrs=_numeric(match, "mansfield_rs"),
    ).sort_values(["_rs", "_mrs"], ascending=[False, False], kind="mergesort")
    groups = [
        {"sector": name, "total": len(g), "leaders": g.head(top_n).drop(columns=["_sector", "_rs", "_mrs"])}
        for name, g in ranked.groupby("_sector", sort=False)  # in order of each sector's top stock
    ]
    groups = sorted(groups, key=lambda g: (g["sector"] == UNCLASSIFIED, -g["total"]))
    present = {g["sector"].strip() for g in groups}
    names = dict.fromkeys(n.strip() for n in (all_sectors or []) if n and n.strip())  # dedupe, keep order
    empty = [{"sector": name, "total": 0, "leaders": match.iloc[:0]}
             for name in names if name not in present and name != UNCLASSIFIED]
    split = len(groups) - (UNCLASSIFIED in present)  # keep Unclassified last
    return groups[:split] + empty + groups[split:]


def detail_tickers(tables: dict, first: str | None = None) -> list[str]:
    """Stock-detail choices: `first` (a searched ticker), then Match, Stage 2 +
    Mansfield, and whatever Table 2 shows — no duplicates."""
    out = [first] if first else []
    for key in ("match", "stage2", "minervini_display"):
        out += tables[key]["ticker"].dropna().tolist()
    return list(dict.fromkeys(out))
