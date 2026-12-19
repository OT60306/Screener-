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
