"""Shared UI helpers: styling, formatting, cached market data, the portfolio snapshot."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tfsa import db, market
from tfsa.constants import DEFAULT_FX_FEE
from tfsa.portfolio import (PortfolioState, build_portfolio, cash_cad, holdings_table,
                            money_weighted_return)
from tfsa.room import RoomResult, compute_room

# Categorical palette (fixed order, validated for CVD separation on dark surfaces)
SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
GAIN, LOSS, MUTED = "#22c55e", "#f87171", "#94a3b8"
SURFACE = "#111a2e"

CSS = """
<style>
:root { --card:#111a2e; --card-border:#1f2a44; --muted:#94a3b8; --gain:#22c55e; --loss:#f87171; --accent:#34d399; }
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1400px; }
h1, h2, h3 { letter-spacing: -0.01em; }
.page-title { display:flex; align-items:baseline; gap:.75rem; flex-wrap:wrap; margin-bottom:.25rem; }
.page-title h1 { font-size: 1.9rem; margin: 0; padding: 0; }
.subtle { color: var(--muted); font-size: .9rem; }
.badge { display:inline-block; padding:.12rem .55rem; border-radius:999px; font-size:.75rem; font-weight:600;
         border:1px solid var(--card-border); color: var(--muted); }
.badge.live { color: var(--gain); border-color: rgba(34,197,94,.35); background: rgba(34,197,94,.08); }
.badge.stale { color: #fbbf24; border-color: rgba(251,191,36,.35); background: rgba(251,191,36,.08); }
.kpi { background: var(--card); border:1px solid var(--card-border); border-radius:14px; padding: 14px 16px 12px;
       height: 100%; }
.kpi .label { color: var(--muted); font-size:.78rem; text-transform: uppercase; letter-spacing:.06em; font-weight:600; }
.kpi .value { font-size: 1.55rem; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }
.kpi .delta { font-size: .85rem; margin-top: 2px; font-variant-numeric: tabular-nums; color: var(--muted); }
.kpi .delta.gain { color: var(--gain); } .kpi .delta.loss { color: var(--loss); }
.kpi.hero { background: linear-gradient(135deg, rgba(52,211,153,.14), rgba(51,140,237,.10)); border-color: rgba(52,211,153,.3); }
.kpi.hero .value { font-size: 2rem; }
.card { background: var(--card); border:1px solid var(--card-border); border-radius:14px; padding: 16px 18px; margin-bottom: 12px; }
.idea-head { display:flex; justify-content:space-between; align-items:center; gap:.5rem; flex-wrap:wrap; }
.idea-sym { font-size:1.25rem; font-weight:700; }
.pill { display:inline-block; padding:.1rem .5rem; border-radius:6px; font-size:.75rem; font-weight:600; margin-left:.35rem; }
.pill.watching { background: rgba(51,140,237,.15); color:#7db7f5; }
.pill.open { background: rgba(34,197,94,.15); color:#4ade80; }
.pill.closed { background: rgba(148,163,184,.15); color:#cbd5e1; }
.pill.alert { background: rgba(251,191,36,.15); color:#fbbf24; }
.meter { position:relative; height:8px; border-radius:999px; background:#1f2a44; margin: 10px 0 4px; }
.meter > .fill { position:absolute; top:0; bottom:0; border-radius:999px; }
.meter > .tick { position:absolute; top:-4px; width:3px; height:16px; border-radius:2px; background:#e5e7eb; }
.meter-labels { display:flex; justify-content:space-between; font-size:.75rem; color: var(--muted); }
div[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
section[data-testid="stSidebar"] .sidebar-brand { font-weight: 800; font-size: 1.15rem; letter-spacing: -.01em; }
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


# --------------------------------------------------------------------------- formatting

def money(x, decimals: int = 2, signed: bool = False) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    sign = "+" if signed and x > 0 else ("−" if x < 0 else "")
    return f"{sign}${abs(x):,.{decimals}f}"


def pct(x, signed: bool = True, decimals: int = 2) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    sign = "+" if signed and x > 0 else ("−" if x < 0 else "")
    return f"{sign}{abs(x) * 100:.{decimals}f}%"


def tone(x) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)) or abs(x) < 1e-9:
        return ""
    return "gain" if x > 0 else "loss"


def arrow(x) -> str:
    t = tone(x)
    return "▲ " if t == "gain" else ("▼ " if t == "loss" else "")


def kpi(label: str, value: str, delta: str | None = None, delta_tone: str = "", hero: bool = False,
        help_text: str | None = None) -> None:
    title = f' title="{help_text}"' if help_text else ""
    d = f'<div class="delta {delta_tone}">{delta}</div>' if delta else '<div class="delta">&nbsp;</div>'
    st.markdown(
        f'<div class="kpi{" hero" if hero else ""}"{title}><div class="label">{label}</div>'
        f'<div class="value">{value}</div>{d}</div>',
        unsafe_allow_html=True,
    )


def page_header(title: str, subtitle: str | None = None, badge: str | None = None, badge_kind: str = "") -> None:
    b = f'<span class="badge {badge_kind}">{badge}</span>' if badge else ""
    st.markdown(f'<div class="page-title"><h1>{title}</h1>{b}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="subtle">{subtitle}</div>', unsafe_allow_html=True)
    st.write("")


def style_fig(fig: go.Figure, height: int = 360, legend: bool = True) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=30, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#cbd5e1", size=12),
        hoverlabel=dict(bgcolor="#0b1220", bordercolor="#1f2a44", font_color="#e5e7eb"),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, bgcolor="rgba(0,0,0,0)"),
    )
    fig.update_xaxes(showgrid=False, linecolor="#1f2a44", zeroline=False)
    fig.update_yaxes(gridcolor="rgba(148,163,184,.12)", zeroline=False, linecolor="rgba(0,0,0,0)")
    return fig


# --------------------------------------------------------------------------- settings

@dataclass
class Settings:
    birth_year: int | None
    fx_fee: float
    anchor_year: int | None
    anchor_room: float | None
    count_transfers: bool
    limit_overrides: dict[int, float] = field(default_factory=dict)


def load_settings() -> Settings:
    lo = db.get_setting("limit_overrides", {}) or {}
    return Settings(
        birth_year=db.get_setting("birth_year"),
        fx_fee=float(db.get_setting("fx_fee", DEFAULT_FX_FEE)),
        anchor_year=db.get_setting("anchor_year"),
        anchor_room=db.get_setting("anchor_room"),
        count_transfers=bool(db.get_setting("count_transfers", False)),
        limit_overrides={int(k): float(v) for k, v in lo.items()},
    )


def data_changed() -> None:
    """Call after any write so cached views recompute."""
    st.session_state["data_version"] = st.session_state.get("data_version", 0) + 1


# --------------------------------------------------------------------------- market data (cached)

@st.cache_data(ttl=300, show_spinner=False)
def _quotes(tickers: tuple[str, ...], nonce: int) -> tuple[dict, bool, str]:
    q, live = market.get_quotes(list(tickers))
    return q, live, datetime.now().strftime("%H:%M")


@st.cache_data(ttl=3600, show_spinner=False)
def _history(tickers: tuple[str, ...], start: date, nonce: int) -> pd.DataFrame:
    return market.get_history(list(tickers), start)


def refresh_prices() -> None:
    st.session_state["price_nonce"] = st.session_state.get("price_nonce", 0) + 1


def _resolve_all(symbols: list[str], hints: dict[str, str | None]) -> dict[str, str]:
    tmap = db.get_ticker_map()
    out = {s: tmap[s]["yf_ticker"] for s in symbols if s in tmap}
    todo = [s for s in symbols if s not in tmap]
    if todo:
        with st.spinner(f"Looking up {len(todo)} ticker(s) on Yahoo Finance…"):
            for s in todo:
                out[s], _ = market.resolve_symbol(s, hints.get(s))
    return out


# --------------------------------------------------------------------------- snapshot

@dataclass
class Snapshot:
    txns: pd.DataFrame
    settings: Settings
    state: PortfolioState
    tickers: dict[str, str]
    quote_ccy: dict[str, str]
    quotes: dict[str, dict]
    live: bool
    fetched_at: str
    fx: float
    holdings: pd.DataFrame
    cash: float
    room: RoomResult

    @property
    def invested_value(self) -> float:
        return float(self.holdings["Market value (CAD)"].sum()) if not self.holdings.empty else 0.0

    @property
    def total_value(self) -> float:
        return self.invested_value + self.cash

    @property
    def unrealized(self) -> float:
        return float(self.holdings["Unrealized (CAD)"].sum()) if not self.holdings.empty else 0.0

    @property
    def day_change(self) -> float:
        return float(self.holdings["Day change (CAD)"].sum(skipna=True)) if not self.holdings.empty else 0.0

    @property
    def total_return(self) -> float:
        return self.total_value - self.state.net_contributions

    @property
    def mwr(self) -> float | None:
        return money_weighted_return(self.state, self.total_value)

    def history(self) -> pd.DataFrame:
        from tfsa.portfolio import value_history
        if self.txns.empty:
            return pd.DataFrame()
        start = pd.Timestamp(self.txns["date"].min()).date()
        tick = tuple(sorted(set(self.tickers.values()) | {market.FX_TICKER}))
        closes = _history(tick, start, st.session_state.get("price_nonce", 0))
        fx_series = closes[market.FX_TICKER].dropna() if market.FX_TICKER in closes.columns else None
        return value_history(self.txns, closes, self.tickers, self.quote_ccy, fx_series, self.fx)


def snapshot() -> Snapshot:
    s = load_settings()
    txns = db.load_transactions()
    hints = market.currency_hints(txns)
    symbols = sorted(txns.loc[txns["symbol"].notna() & txns["type"].isin(["BUY", "SELL"]), "symbol"].unique()) \
        if not txns.empty else []
    tickers = _resolve_all(symbols, hints)
    tmap = db.get_ticker_map()
    nonce = st.session_state.get("price_nonce", 0)
    quotes, live, fetched = _quotes(tuple(sorted(set(tickers.values()) | {market.FX_TICKER})), nonce)
    fx = quotes.get(market.FX_TICKER, {}).get("price", 1.37)

    sec_ccy = {}
    quote_ccy = {}
    for sym, tkr in tickers.items():
        ccy = (tmap.get(sym) or {}).get("currency") or quotes.get(tkr, {}).get("currency") or hints.get(sym)
        if ccy:
            sec_ccy[sym] = ccy
            quote_ccy[tkr] = ccy
            if tkr in quotes:
                quotes[tkr]["currency"] = ccy

    fx_hist = None  # trade-date FX only matters for USD-settled rows; use spot as fallback
    if not txns.empty and (txns["settle_currency"] == "USD").any():
        start = pd.Timestamp(txns["date"].min()).date()
        h = _history((market.FX_TICKER,), start, nonce)
        fx_hist = h[market.FX_TICKER].dropna() if market.FX_TICKER in h.columns else None

    state = build_portfolio(txns, sec_ccy, fx_hist, fx, s.fx_fee)
    holdings = holdings_table(state, quotes, tickers, fx, s.fx_fee)
    room = compute_room(txns, s.birth_year, date.today(), s.anchor_year, s.anchor_room,
                        s.count_transfers, s.limit_overrides)
    return Snapshot(txns, s, state, tickers, quote_ccy, quotes, live, fetched, fx, holdings,
                    cash_cad(state, fx), room)


def price_badge(snap: Snapshot) -> tuple[str, str]:
    if not snap.quotes:
        return "no prices", "stale"
    if snap.live:
        return f"live · {snap.fetched_at} · USD/CAD {snap.fx:.4f}", "live"
    return f"cached prices · USD/CAD {snap.fx:.4f}", "stale"


def empty_state() -> None:
    st.markdown(
        '<div class="card"><h3 style="margin-top:0">No transactions yet</h3>'
        '<div class="subtle">Import a Wealthsimple CSV on the <b>Transactions</b> page, add trades by hand, '
        'or load the bundled sample portfolio to explore the dashboard.</div></div>',
        unsafe_allow_html=True,
    )
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("Load sample data", type="primary", width="stretch"):
        load_sample()
        st.rerun()
    c2.page_link("views/transactions.py", label="Go to import", icon=":material/upload:")


def load_sample() -> None:
    from pathlib import Path

    from tfsa.importer import parse_csv
    p = Path(__file__).resolve().parent.parent / "sample_data" / "wealthsimple_statement_sample.csv"
    res = parse_csv(p.read_bytes())
    new, dup = db.insert_transactions(res.transactions)
    db.log_import(p.name, res.format, len(res.transactions), new, dup)
    if db.get_setting("birth_year") is None:
        db.set_setting("birth_year", 2004)
    data_changed()
