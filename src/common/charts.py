from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from src.trading import indicators as ind

DISPLAY_DAYS = 252  # ~1 trading year — the chart shows this window even though
                     # indicators are computed over the full fetched history so
                     # long-lookback EMAs/SMAs stay accurate at the window's edge

# Passed to st.plotly_chart via render_price_chart: no pan/zoom/box-select/
# toolbar/hover-driven interaction — a fixed, read-only view.
PLOTLY_CONFIG = {"staticPlot": True, "displayModeBar": False}

# Solid, high-contrast up/down colors — shared by the candlesticks and the
# volume bars so an up/down day reads the same color in both panels.
UP_COLOR = "#089981"
DOWN_COLOR = "#F23645"


def price_chart(
    df: pd.DataFrame, ticker: str, pivot_info: dict | None = None,
    ema_spans: tuple[int, int, int] = (50, 150, 200), display_bars: int = DISPLAY_DAYS,
    timeframe_label: str = "1Y", weekly_reads: dict | None = None,
) -> go.Figure:
    """One chart component used on Page 1 (index), Page 2 (scanner detail),
    and Page 3 (health report) — a single TradingView-style panel: candlestick
    + EMA overlay + pivot/breakout marker on top, volume synced underneath.
    White background, no pan/zoom/click interaction — render with
    render_price_chart() below, not st.plotly_chart() directly, so every
    caller gets the same static, fixed-window behavior. `ema_spans`/
    `display_bars`/`timeframe_label` let a weekly-timeframe caller pass
    week-scaled EMA spans and a shorter visible bar count (see the weekly-only
    Trading Scanner) instead of the daily 50/150/200-day defaults —
    matched to the Trend Template's own 50/150/200-day SMA windows so the
    overlay lines up with what Stage 2's checklist is actually checking.
    `weekly_reads` (src/trading/weekly_reads.py) adds the WMA30 line,
    support/resistance lines and a Mansfield RS panel; without it the figure
    is the plain two-panel chart."""
    reads = weekly_reads or {}
    mansfield = reads.get("mansfield")
    emas = {span: ind.ema(df, span) for span in ema_spans}  # computed on full history for accuracy...
    display_df = df.tail(display_bars)                       # ...then trimmed to the visible window

    fig = make_subplots(
        rows=3 if mansfield else 2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.6, 0.18, 0.22] if mansfield else [0.75, 0.25],
        vertical_spacing=0.03,
    )

    fig.add_trace(
        go.Candlestick(
            x=display_df.index, open=display_df["Open"], high=display_df["High"],
            low=display_df["Low"], close=display_df["Close"], name=ticker, showlegend=False,
            increasing_line_color=UP_COLOR, increasing_fillcolor=UP_COLOR,
            decreasing_line_color=DOWN_COLOR, decreasing_fillcolor=DOWN_COLOR,
        ),
        row=1, col=1,
    )

    for span, color in zip(ema_spans, ("#f2a900", "#4c78a8", "#54a24b")):
        e = emas[span]
        if e is not None:
            e = e.tail(display_bars)
            fig.add_trace(
                go.Scatter(x=e.index, y=e, mode="lines", name=f"EMA{span}", line=dict(width=1.3, color=color)),
                row=1, col=1,
            )

    if reads.get("trend"):
        m = reads["trend"]["wma_series"]
        m = m.loc[m.index >= display_df.index[0]]
        fig.add_trace(
            go.Scatter(x=m.index, y=m, mode="lines", name="WMA30", line=dict(width=2.4, color="#1B1931")),
            row=1, col=1,
        )
    # traces, not add_hline: shapes don't extend the y-axis, so a level outside
    # the candles' range would silently not show
    for key, color, position in (("resistance", DOWN_COLOR, "top right"), ("support", UP_COLOR, "bottom right")):
        level = (reads.get("levels") or {}).get(key)
        if level:
            label = f"{key.title()} {level['price']:.2f}"
            fig.add_trace(
                go.Scatter(x=[display_df.index[0], display_df.index[-1]], y=[level["price"]] * 2,
                           mode="lines+text", text=[label, ""], textposition=position,
                           textfont=dict(color=color), name=label, showlegend=False,
                           line=dict(width=1.5, color=color, dash="dot")),
                row=1, col=1,
            )

    if pivot_info and pivot_info.get("pivot_price"):
        fig.add_hline(
            y=pivot_info["pivot_price"],
            line_dash="dash",
            line_color="orange",
            annotation_text=f"Pivot {pivot_info['pivot_price']:.2f}"
            + (" — breakout" if pivot_info.get("breakout") else ""),
            row=1, col=1,
        )

    up = display_df["Close"] >= display_df["Open"]
    vol_colors = [UP_COLOR if u else DOWN_COLOR for u in up]
    fig.add_trace(
        go.Bar(x=display_df.index, y=display_df["Volume"], marker_color=vol_colors, name="Volume", showlegend=False),
        row=2, col=1,
    )

    if mansfield:
        mrs = mansfield["series"]
        mrs = mrs.loc[mrs.index >= display_df.index[0]]
        fig.add_trace(
            go.Scatter(x=mrs.index, y=mrs, mode="lines", name="Mansfield RS", showlegend=False,
                       line=dict(width=1.8, color="#4c78a8")),
            row=3, col=1,
        )
        fig.add_hline(y=0, line_color="rgba(27,25,49,0.5)", line_width=1, row=3, col=1)
        fig.add_annotation(text="Mansfield RS", showarrow=False, xref="paper", x=0.01, xanchor="left",
                           yref="y3 domain", y=0.97, yanchor="top")

    fig.update_layout(
        title=dict(text=f"{ticker} — price / EMA / volume ({timeframe_label})", y=0.99, yanchor="top", x=0, xanchor="left",
                    font=dict(color="#000000")),
        xaxis_rangeslider_visible=False,
        height=700 if mansfield else 560,
        margin=dict(l=10, r=10, t=60, b=10),
        dragmode=False,
        # legend sits inside the top-left of the price panel (not in the
        # margin) so it never competes with the title above it for space
        legend=dict(
            orientation="h", yanchor="top", y=0.97, xanchor="left", x=0.01,
            bgcolor="rgba(255,255,255,0.75)", bordercolor="rgba(27,25,49,0.15)", borderwidth=1,
            font=dict(color="#000000"),
        ),
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font=dict(color="#000000"),
    )
    fig.update_xaxes(gridcolor="rgba(27,25,49,0.10)", fixedrange=True, tickfont=dict(color="#000000"),
                      title_font=dict(color="#000000"))
    fig.update_yaxes(gridcolor="rgba(27,25,49,0.10)", fixedrange=True, tickfont=dict(color="#000000"),
                      title_font=dict(color="#000000"))
    return fig


def render_price_chart(
    df: pd.DataFrame, ticker: str, pivot_info: dict | None = None,
    ema_spans: tuple[int, int, int] = (50, 150, 200), display_bars: int = DISPLAY_DAYS,
    timeframe_label: str = "1Y", weekly_reads: dict | None = None,
) -> None:
    """Builds and renders price_chart() with the fixed, non-interactive,
    white-background config every page should use — call this instead of
    st.plotly_chart(price_chart(...)) directly."""
    st.plotly_chart(
        price_chart(df, ticker, pivot_info, ema_spans, display_bars, timeframe_label, weekly_reads),
        width="stretch", config=PLOTLY_CONFIG,
    )


def stage_cycle_chart(ticker: str, weekly: pd.DataFrame, wma_series: pd.Series | None,
                      breadth: dict | None, display_weeks: int = 52,
                      breadth_label: str = "S&P 500") -> go.Figure:
    """Market Stage Cycle panel (Page 1): weekly candles + 30-week WMA on
    top, S&P 500 A/D line (+ its 30-week MA) in the middle, Momentum Index
    (200-day MA of net advances) as +/- bars underneath. Same static,
    white-background look as price_chart()."""
    has_breadth = breadth is not None
    rows = 3 if has_breadth else 1
    fig = make_subplots(
        rows=rows, cols=1, shared_xaxes=True, vertical_spacing=0.04,
        row_heights=[0.5, 0.25, 0.25] if has_breadth else [1.0],
        subplot_titles=(f"{ticker} weekly + WMA30", f"A/D line ({breadth_label}) + 30-wk MA", "Momentum Index")
        if has_breadth else (f"{ticker} weekly + WMA30",),
    )
    w = weekly.tail(display_weeks)
    fig.add_trace(go.Candlestick(
        x=w.index, open=w["Open"], high=w["High"], low=w["Low"], close=w["Close"], name=ticker,
        showlegend=False, increasing_line_color=UP_COLOR, increasing_fillcolor=UP_COLOR,
        decreasing_line_color=DOWN_COLOR, decreasing_fillcolor=DOWN_COLOR,
    ), row=1, col=1)
    if wma_series is not None:
        m = wma_series.loc[wma_series.index >= w.index[0]]
        fig.add_trace(go.Scatter(x=m.index, y=m, mode="lines", name="WMA30",
                                 line=dict(width=2, color="#4c78a8"), showlegend=False), row=1, col=1)
    if has_breadth:
        ad, ad_ma, mi = breadth["ad_line_weekly"], breadth["ad_ma_weekly"], breadth["mi_weekly"]
        fig.add_trace(go.Scatter(x=ad.index, y=ad, mode="lines", line=dict(width=1.8, color="#1B1931"),
                                 showlegend=False), row=2, col=1)
        fig.add_trace(go.Scatter(x=ad_ma.index, y=ad_ma, mode="lines", line=dict(width=1.3, color="#f2a900", dash="dot"),
                                 showlegend=False), row=2, col=1)
        fig.add_trace(go.Bar(x=mi.index, y=mi, marker_color=[UP_COLOR if v > 0 else DOWN_COLOR for v in mi],
                             showlegend=False), row=3, col=1)
        fig.add_hline(y=0, line_color="rgba(27,25,49,0.5)", line_width=1, row=3, col=1)
    fig.update_layout(
        xaxis_rangeslider_visible=False, height=720 if has_breadth else 420,
        margin=dict(l=10, r=10, t=40, b=10), dragmode=False,
        paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", font=dict(color="#000000"),
    )
    fig.update_annotations(font=dict(color="#000000", size=13))
    fig.update_xaxes(gridcolor="rgba(27,25,49,0.10)", fixedrange=True, tickfont=dict(color="#000000"))
    fig.update_yaxes(gridcolor="rgba(27,25,49,0.10)", fixedrange=True, tickfont=dict(color="#000000"))
    return fig


# ------------------------------------------------------- sector rotation
# Quadrant colors (validated for colour-blind separation on white); every
# point also carries its ETF label, so colour is never the only cue.
QUADRANT_COLORS = {"Leading": "#089981", "Weakening": "#D99000", "Lagging": "#F23645", "Improving": "#2F6FDB"}
_INK, _GRID, _MUTED = "#1B1931", "rgba(27,25,49,0.10)", "#6B6880"
STAGE_COLORS = {1: "#8A8799", 2: UP_COLOR, 3: "#D99000", 4: DOWN_COLOR}


def _white_layout(fig: go.Figure, height: int, **kw) -> go.Figure:
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=10), dragmode=False,
                      paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", font=dict(color=_INK, size=12),
                      showlegend=False, **kw)
    fig.update_layout(title_font_color=_INK, title_x=0.01, title_xanchor="left")
    fig.update_xaxes(gridcolor=_GRID, zeroline=False, fixedrange=True, tickfont=dict(color=_INK), automargin=True)
    fig.update_yaxes(gridcolor=_GRID, zeroline=False, fixedrange=True, tickfont=dict(color=_INK), automargin=True)
    return fig


def rotation_map_chart(rows: list[dict], benchmark: str) -> go.Figure:
    """RRG-style map: x = RS-Ratio, y = RS-Momentum (both centred on 100),
    one trail per sector ending in a labelled dot at the latest week."""
    fig = go.Figure()
    xs, ys = [100.0], [100.0]
    for r in rows:
        t = r.get("rrg_tail")
        if t is None or t.empty:
            continue
        xs += list(t["rs_ratio"]); ys += list(t["rs_momentum"])
        color = QUADRANT_COLORS[r["quadrant"]]
        fig.add_trace(go.Scatter(x=t["rs_ratio"], y=t["rs_momentum"], mode="lines+markers",
                                 line=dict(color=color, width=2), opacity=0.45,
                                 marker=dict(size=4, color=color), hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=[t["rs_ratio"].iloc[-1]], y=[t["rs_momentum"].iloc[-1]], mode="markers+text",
                                 marker=dict(size=13, color=color, line=dict(color="#FFFFFF", width=2)),
                                 text=[r["etf"]], textposition="top center",
                                 textfont=dict(color=_INK, size=12)))
    pad_x = max(abs(v - 100) for v in xs) * 1.15 + 0.5
    pad_y = max(abs(v - 100) for v in ys) * 1.15 + 0.5
    x0, x1, y0, y1 = 100 - pad_x, 100 + pad_x, 100 - pad_y, 100 + pad_y
    shade = {"Leading": (100, x1, 100, y1), "Weakening": (100, x1, y0, 100),
             "Lagging": (x0, 100, y0, 100), "Improving": (x0, 100, 100, y1)}
    corner = {"Leading": (x1, y1, "right", "top"), "Weakening": (x1, y0, "right", "bottom"),
              "Lagging": (x0, y0, "left", "bottom"), "Improving": (x0, y1, "left", "top")}
    for q, (a, b, c, d) in shade.items():
        fig.add_shape(type="rect", x0=a, x1=b, y0=c, y1=d, line_width=0, layer="below",
                      fillcolor=QUADRANT_COLORS[q], opacity=0.07)
        x, y, xa, ya = corner[q]
        fig.add_annotation(x=x, y=y, text=f"<b>{q}</b>", showarrow=False, xanchor=xa, yanchor=ya,
                           font=dict(color=QUADRANT_COLORS[q], size=14))
    fig.add_hline(y=100, line_color="rgba(27,25,49,0.45)", line_width=1)
    fig.add_vline(x=100, line_color="rgba(27,25,49,0.45)", line_width=1)
    _white_layout(fig, 560, title=dict(text=f"Rotation map vs {benchmark} — trail = last weeks, dot = this week",
                                       font=dict(size=14)))
    fig.update_xaxes(range=[x0, x1], title=dict(text="RS-Ratio  (right = stronger than " + benchmark + ")",
                                                font=dict(color=_MUTED)))
    fig.update_yaxes(range=[y0, y1], title=dict(text="RS-Momentum  (up = gaining strength)",
                                                font=dict(color=_MUTED)))
    return fig


def sector_strength_chart(rows: list[dict], benchmark: str) -> go.Figure:
    """Horizontal bars of Mansfield RS, strongest on top, each labelled with
    the sector's stage and the RS line's direction."""
    data = sorted([r for r in rows if r.get("mansfield") is not None], key=lambda r: r["mansfield"])
    arrow = {"up": "▲", "down": "▼", "flat": "■"}
    fig = go.Figure(go.Bar(
        x=[r["mansfield"] for r in data], y=[f"{r['sector']} ({r['etf']})" for r in data], orientation="h",
        marker=dict(color=[UP_COLOR if r["mansfield"] > 0 else DOWN_COLOR for r in data], cornerradius=4),
        text=[f"{r['mansfield']:+.1f} {arrow.get(r['mansfield_direction'], '')} · Stage {r['stage'] or '?'}"
              for r in data],
        textposition="outside", textfont=dict(color=_INK, size=12), cliponaxis=False,
    ))
    fig.add_vline(x=0, line_color="rgba(27,25,49,0.5)", line_width=1)
    vmax = max(max([abs(r["mansfield"]) for r in data] or [1]), 0.5) * 1.6
    _white_layout(fig, 60 + 34 * max(len(data), 1),
                  title=dict(text=f"Strength — Mansfield RS vs {benchmark} (▲▼ = line direction over 4 wk)",
                             font=dict(size=14)), bargap=0.25)
    fig.update_xaxes(range=[-vmax, vmax])
    return fig


def sector_performance_heatmap(rows: list[dict], benchmark: str) -> go.Figure:
    """Sector return minus benchmark return, per window. Rows in the order
    given; every cell carries its number so colour is never the only cue."""
    labels = ["Today"] + list((rows[0]["performance"] if rows else {}).keys())
    z = [[r["day_vs_bench"]] + list(r["performance"].values()) for r in rows]
    text = [["n/a" if v is None else f"{v:+.1f}%" for v in zr] for zr in z]
    vals = [abs(v) for zr in z for v in zr if v is not None]
    lim = max(max(vals or [1]), 0.5)
    fig = go.Figure(go.Heatmap(
        z=[[float("nan") if v is None else v for v in zr] for zr in z], x=labels,
        y=[f"{r['sector']} ({r['etf']})" for r in rows], text=text, texttemplate="%{text}",
        textfont=dict(size=12), zmin=-lim, zmax=lim, zmid=0, showscale=False, xgap=2, ygap=2,
        colorscale=[[0, DOWN_COLOR], [0.5, "#F2F1F4"], [1, UP_COLOR]],
    ))
    _white_layout(fig, 60 + 34 * max(len(rows), 1),
                  title=dict(text=f"Return vs {benchmark} (percentage points) — green = beat {benchmark}",
                             font=dict(size=14)))
    fig.update_layout(margin=dict(l=10, r=10, t=60, b=10))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(side="bottom", showgrid=False, ticks="")
    fig.update_yaxes(ticks="")
    return fig


def money_flow_chart(rows: list[dict], days: int) -> go.Figure:
    """Chaikin Money Flow per sector ETF, highest on top."""
    data = sorted([r for r in rows if r.get("cmf") is not None], key=lambda r: r["cmf"])
    fig = go.Figure(go.Bar(
        x=[r["cmf"] for r in data], y=[f"{r['sector']} ({r['etf']})" for r in data], orientation="h",
        marker=dict(color=[UP_COLOR if r["cmf"] > 0 else DOWN_COLOR for r in data], cornerradius=4),
        text=[f"{r['cmf']:+.2f}" for r in data], textposition="outside",
        textfont=dict(color=_INK, size=12), cliponaxis=False,
    ))
    fig.add_vline(x=0, line_color="rgba(27,25,49,0.5)", line_width=1)
    vmax = max(max([abs(r["cmf"]) for r in data] or [0.1]), 0.05) * 1.4
    _white_layout(fig, 60 + 34 * max(len(data), 1),
                  title=dict(text=f"Money flow — Chaikin Money Flow, {days} days (+ = buying pressure)",
                             font=dict(size=14)), bargap=0.25)
    fig.update_xaxes(range=[-vmax, vmax])
    return fig
