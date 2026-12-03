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
:root { --bg:#0b1220; --card:#111a2e; --line:#1f2a44; --muted:#8b98ad; --text:#e5e7eb;
        --gain:#34d399; --loss:#f87171; --accent:#60a5fa; }
html, body, [class*="st-"] { font-feature-settings: "tnum" 1, "cv11" 1; }
.block-container { padding-top: 2rem; padding-bottom: 3rem; max-width: 1240px; }
h1, h2, h3 { letter-spacing: -0.01em; font-weight: 650; }
h3 { font-size: 1rem !important; color: var(--text); margin: 1.4rem 0 .5rem !important; padding: 0 0 .45rem !important;
     border-bottom: 1px solid var(--line); }
hr { border-color: var(--line); }

/* page header */
.page-title { display:flex; align-items:baseline; justify-content:space-between; gap:1rem; flex-wrap:wrap; margin-bottom:.15rem; }
.page-title h1 { font-size: 1.55rem; margin: 0; padding: 0; }
.subtle { color: var(--muted); font-size: .86rem; }
.asof { color: var(--muted); font-size: .8rem; display:flex; align-items:center; gap:.45rem; }
.dot { width:7px; height:7px; border-radius:50%; background: var(--muted); display:inline-block; }
.dot.live { background: var(--gain); } .dot.stale { background: #fbbf24; }
.badge { display:inline-block; padding:.1rem .5rem; border-radius:999px; font-size:.72rem; font-weight:600;
         border:1px solid var(--line); color: var(--muted); }
.badge.live { color: var(--gain); border-color: rgba(52,211,153,.35); background: rgba(52,211,153,.08); }
.badge.stale { color: #fbbf24; border-color: rgba(251,191,36,.35); background: rgba(251,191,36,.08); }

/* stat strip: flat figures separated by hairlines, no boxes */
.strip { display:grid; grid-template-columns: repeat(var(--n,5), minmax(0,1fr)); border-top:1px solid var(--line);
         border-bottom:1px solid var(--line); margin: .9rem 0 .4rem; }
.stat { padding: .85rem 1rem .8rem; border-left:1px solid var(--line); }
.stat:first-child { border-left:none; padding-left:0; }
.stat .label { color: var(--muted); font-size:.7rem; text-transform: uppercase; letter-spacing:.08em; font-weight:600; }
.stat .value { font-size: clamp(1.05rem, 2.1vw, 1.5rem); font-weight: 650; margin-top: .2rem; font-variant-numeric: tabular-nums;
               line-height:1.15; white-space: nowrap; }
.stat .delta { font-size: .8rem; margin-top: .15rem; color: var(--muted); font-variant-numeric: tabular-nums; }
.gain { color: var(--gain) !important; } .loss { color: var(--loss) !important; }

/* commentary */
.note { border-left: 2px solid var(--accent); background: rgba(96,165,250,.06); padding: .7rem 1rem; border-radius: 0 6px 6px 0;
        margin: .8rem 0 .2rem; font-size: .9rem; line-height: 1.55; color: #cbd5e1; }
.note b { color: var(--text); }
.note ul { margin: 0; padding-left: 1.1rem; } .note li { margin: .1rem 0; }

/* compact tables */
table.dt { width:100%; border-collapse: collapse; font-size:.86rem; font-variant-numeric: tabular-nums; border:none; }
table.dt th, table.dt td { border-left:none !important; border-right:none !important; border-top:none; }
table.dt th { text-align:right; color: var(--muted); font-weight:600; font-size:.7rem; text-transform:uppercase;
              letter-spacing:.07em; padding:.4rem .6rem; border-bottom:1px solid var(--line); white-space:nowrap; }
table.dt td { text-align:right; padding:.5rem .6rem; border-bottom:1px solid rgba(31,42,68,.6); white-space:nowrap; }
table.dt th:first-child, table.dt td:first-child { text-align:left; padding-left:0; }
table.dt tr.total td { border-top:1px solid var(--line); border-bottom:none; font-weight:650; }
table.dt .sym { font-weight:650; } table.dt .sub { color: var(--muted); font-size:.75rem; display:block; font-weight:400; }
.wbar { display:inline-block; vertical-align:middle; height:5px; border-radius:3px; background: var(--accent); opacity:.85; margin-right:.5rem; }

/* cards still used by ideas / settings pages */
.card { background: var(--card); border:1px solid var(--line); border-radius:10px; padding: 14px 16px; margin-bottom: 12px; }
.kpi { background: transparent; border:none; border-top:1px solid var(--line); padding: 10px 2px 6px; height:100%; }
.kpi .label { color: var(--muted); font-size:.7rem; text-transform: uppercase; letter-spacing:.08em; font-weight:600; }
.kpi .value { font-size: 1.4rem; font-weight: 650; margin-top: 2px; font-variant-numeric: tabular-nums; }
.kpi .delta { font-size: .8rem; margin-top: 2px; font-variant-numeric: tabular-nums; color: var(--muted); }
.kpi .delta.gain { color: var(--gain); } .kpi .delta.loss { color: var(--loss); }
.kpi.hero .value { font-size: 1.6rem; }
.idea-head { display:flex; justify-content:space-between; align-items:center; gap:.5rem; flex-wrap:wrap; }
.idea-sym { font-size:1.2rem; font-weight:650; }
.pill { display:inline-block; padding:.1rem .5rem; border-radius:6px; font-size:.72rem; font-weight:600; margin-left:.35rem; }
.pill.watching { background: rgba(96,165,250,.15); color:#93c5fd; }
.pill.open { background: rgba(52,211,153,.15); color:#6ee7b7; }
.pill.closed { background: rgba(148,163,184,.15); color:#cbd5e1; }
.pill.alert { background: rgba(251,191,36,.15); color:#fbbf24; }
.meter { position:relative; height:6px; border-radius:999px; background:#1f2a44; margin: 10px 0 4px; }
.meter > .fill { position:absolute; top:0; bottom:0; border-radius:999px; }
.meter > .tick { position:absolute; top:-4px; width:3px; height:14px; border-radius:2px; background:#e5e7eb; }
.meter-labels { display:flex; justify-content:space-between; font-size:.75rem; color: var(--muted); }
div[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; font-size: 1.3rem; }
div[data-testid="stMetricLabel"] p { color: var(--muted); font-size:.75rem; text-transform:uppercase; letter-spacing:.06em; }
section[data-testid="stSidebar"] .sidebar-brand { font-weight: 750; font-size: 1.05rem; letter-spacing: -.01em; }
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
    b = f'<span class="asof"><span class="dot {badge_kind}"></span>{badge}</span>' if badge else ""
    st.markdown(f'<div class="page-title"><h1>{title}</h1>{b}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="subtle">{subtitle}</div>', unsafe_allow_html=True)


def stat_strip(items: list[tuple]) -> None:
    """One row of flat headline figures. Each item: (label, value, sub, tone)."""
    cells = ""
    for item in items:
        lab, val, sub, tn = (list(item) + [None, ""])[:4]
        cells += (f'<div class="stat"><div class="label">{lab}</div><div class="value {tn}">{val}</div>'
                  f'<div class="delta">{sub or "&nbsp;"}</div></div>')
    st.markdown(f'<div class="strip" style="--n:{len(items)}">{cells}</div>', unsafe_allow_html=True)


def table_html(headers: list[str], rows: list[list[str]], total: list[str] | None = None) -> None:
    """Compact right-aligned table; cells may contain small HTML (tone spans, weight bars)."""
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    if total:
        body += '<tr class="total">' + "".join(f"<td>{c}</td>" for c in total) + "</tr>"
    st.markdown(f'<table class="dt"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>',
                unsafe_allow_html=True)


def toned(text: str, x) -> str:
    t = tone(x)
    return f'<span class="{t}">{text}</span>' if t else text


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

def _local_hhmm(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return datetime.now().strftime("%H:%M")


@st.cache_data(ttl=300, show_spinner=False)
def _quotes(tickers: tuple[str, ...], nonce: int, force: bool = False) -> tuple[dict, bool, str]:
    q, live = market.get_quotes(list(tickers), force=force)
    stamps = [v["fetched_at"] for v in q.values() if v.get("fetched_at")]
    return q, live, _local_hhmm(min(stamps) if stamps else None)


def open_tickers(txns: pd.DataFrame, tickers: dict[str, str]) -> list[str]:
    """Yahoo tickers of symbols that may still be held (closed positions need no live quote)."""
    if txns.empty:
        return []
    t = txns[txns["symbol"].notna()]
    signed = t["quantity"].fillna(0).where(t["type"] == "BUY", -t["quantity"].fillna(0)).where(
        t["type"].isin(["BUY", "SELL"]), 0.0)
    net = signed.groupby(t["symbol"]).sum()
    split = set(t.loc[t["type"] == "SPLIT", "symbol"])
    return sorted({tickers[s] for s in tickers if abs(net.get(s, 0.0)) > 1e-6 or s in split})


@st.cache_data(ttl=3600, show_spinner=False)
def _history(tickers: tuple[str, ...], start: date, nonce: int) -> pd.DataFrame:
    return market.get_history(list(tickers), start)


def refresh_prices() -> None:
    st.session_state["price_nonce"] = st.session_state.get("price_nonce", 0) + 1
    st.session_state["force_quotes"] = True


def _resolve_all(symbols: list[str], hints: dict[str, str | None], txns: pd.DataFrame | None = None) -> dict[str, str]:
    tmap = db.get_ticker_map()
    out = {s: tmap[s]["yf_ticker"] for s in symbols if s in tmap}
    todo = [s for s in symbols if s not in tmap]
    if todo:
        with st.spinner(f"Looking up {len(todo)} ticker(s) on Yahoo Finance…"):
            fx = market.get_fx_rate()[0]
            refs = market.reference_prices_cad(txns, fx)
            for s in todo:
                out[s], _ = market.resolve_symbol(s, hints.get(s), ref_price_cad=refs.get(s), fx=fx)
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

    def closes(self, extra: tuple[str, ...] = ()) -> pd.DataFrame:
        """Daily closes for every traded ticker, USD/CAD and any ``extra`` tickers (e.g. a benchmark)."""
        start = pd.Timestamp(self.txns["date"].min()).date()
        tick = tuple(sorted(set(self.tickers.values()) | {market.FX_TICKER} | set(extra)))
        return _history(tick, start, st.session_state.get("price_nonce", 0))

    def benchmark(self, ticker: str) -> pd.Series:
        """Daily CAD closes of a CAD-listed benchmark ETF (empty if unavailable)."""
        c = self.closes((ticker,))
        return c[ticker].dropna() if ticker in c.columns else pd.Series(dtype=float)

    def history(self) -> pd.DataFrame:
        from tfsa.portfolio import value_history
        if self.txns.empty:
            return pd.DataFrame()
        closes = self.closes()
        fx_series = closes[market.FX_TICKER].dropna() if market.FX_TICKER in closes.columns else None
        return value_history(self.txns, closes, self.tickers, self.quote_ccy, fx_series, self.fx)


def snapshot() -> Snapshot:
    s = load_settings()
    txns = db.load_transactions()
    hints = market.currency_hints(txns)
    symbols = sorted(txns.loc[txns["symbol"].notna() & txns["type"].isin(["BUY", "SELL"]), "symbol"].unique()) \
        if not txns.empty else []
    tickers = _resolve_all(symbols, hints, txns)
    tmap = db.get_ticker_map()
    nonce = st.session_state.get("price_nonce", 0)
    force = st.session_state.pop("force_quotes", False)
    quotes, live, fetched = _quotes(tuple(sorted(set(open_tickers(txns, tickers)) | {market.FX_TICKER})), nonce, force)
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
        return f"Prices as of {snap.fetched_at} · USD/CAD {snap.fx:.4f}", "live"
    return f"Offline: showing last saved prices · USD/CAD {snap.fx:.4f}", "stale"


def commentary(snap: Snapshot) -> list[str]:
    """Three short, data-driven observations: performance, drivers, concentration."""
    s, h, total = snap.state, snap.holdings, snap.total_value
    out: list[str] = []
    ret = snap.total_return
    if s.net_contributions > 0:
        line = (f"<b>Performance.</b> Account value is {money(total, 0)} against {money(s.net_contributions, 0)} "
                f"contributed: {money(ret, 0, signed=True)} ({pct(ret / s.net_contributions)})")
        if snap.mwr is not None:
            line += f", or {pct(snap.mwr, decimals=1)} annualised (money-weighted)"
        out.append(line + ".")
    if not h.empty and total > 0:
        d = h.dropna(subset=["Unrealized (CAD)"]).sort_values("Unrealized (CAD)")
        if len(d) >= 2:
            lo, hi = d.iloc[0], d.iloc[-1]
            out.append(f"<b>Drivers.</b> Best open position {hi['Symbol']} ({money(hi['Unrealized (CAD)'], 0, signed=True)}), "
                       f"weakest {lo['Symbol']} ({money(lo['Unrealized (CAD)'], 0, signed=True)}). Realized "
                       f"{money(s.realized, 0, signed=True)}, dividends {money(s.dividends - s.withholding, 0)} net.")
        w = (h["Market value (CAD)"] / total).sort_values(ascending=False)
        usd = h.loc[h["Currency"] == "USD", "Market value (CAD)"].sum() / total
        top = h.loc[w.index[0], "Symbol"]
        out.append(f"<b>Concentration.</b> Largest holding {top} is {w.iloc[0] * 100:.0f}% of the account; top three "
                   f"{w.iloc[:3].sum() * 100:.0f}%. USD exposure {usd * 100:.0f}%, cash {snap.cash / total * 100:.0f}%.")
    return out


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


DEMO_IDEAS = [
    dict(symbol="NVDA", title="AI capex cycle still has room", conviction=4, status="Watching", tags="ai, semis",
         thesis="Data-centre demand keeps compounding; add on pullbacks toward the 150 area.",
         entry_price=150.0, target_price=190.0, stop_loss=130.0),
    dict(symbol="AAPL", title="Services mix lifts margins", conviction=3, status="Open", tags="quality, buyback",
         thesis="Higher-margin services revenue and steady buybacks support a premium multiple.",
         entry_price=340.0, target_price=400.0, stop_loss=310.0),
    dict(symbol="XEI", title="Canadian dividend ballast", conviction=3, status="Watching", tags="income, canada",
         thesis="Yield plus modest growth as a low-volatility counterweight to the US tech names.",
         entry_price=38.0, target_price=44.0, stop_loss=35.0),
]


def seed_demo() -> None:
    """Fill the demo database with the bundled sample portfolio and a few idea-log entries (once)."""
    if db.load_transactions().empty:
        load_sample()
    if db.load_ideas().empty:
        for idea in DEMO_IDEAS:
            db.save_idea(idea)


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
