import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tfsa import analytics as A
from views.common import (MUTED, empty_state, money, page_header, pct, price_badge, snapshot, stat_strip, style_fig,
                          table_html, tone, toned)

ACCENT, AMBER = "#60a5fa", "#fbbf24"
BENCHMARKS = {
    "XEQT.TO": "XEQT · global equities",
    "VFV.TO": "VFV · S&P 500 (CAD)",
    "VCN.TO": "VCN · Canadian equities",
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Performance & risk", "Time-weighted returns remove the effect of when you deposited, so they measure "
            "the investments, not the timing.", badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()

hist = snap.history()
if hist.empty or len(hist) < 10:
    st.info("Not enough price history yet for performance analytics.")
    st.stop()

key = st.radio("Benchmark", list(BENCHMARKS), format_func=BENCHMARKS.get, horizontal=True,
               help="Your deposits are replayed into this ETF on the same days to see what you'd have had instead.")
name = BENCHMARKS[key].split(" · ")[0]
bench = snap.benchmark(key)

idx = A.twr_index(hist)
have_bench = not bench.empty
if have_bench:
    bench_val = A.benchmark_value(hist, bench)
    bench_idx = A.twr_index(pd.DataFrame({"value": bench_val, "net_contributions": hist["net_contributions"]}))
else:
    bench_val = bench_idx = None
stats = A.risk_stats(idx, bench_idx)

# --- headline figures + read-out ---------------------------------------------------------------------
acct_now = float(hist["value"].iloc[-1])
twr = stats.total_return
items = [("Time-weighted return", pct(twr), f"since {hist.index[0]:%b %Y}", tone(twr))]
if have_bench:
    b_twr = float(bench_idx.iloc[-1] - 1)
    gap = acct_now - float(bench_val.iloc[-1])
    items += [
        (f"{name} (same period)", pct(b_twr), "time-weighted", tone(b_twr)),
        ("Vs. benchmark", f"{(twr - b_twr) * 100:+.2f} pp", f"{money(gap, 0, signed=True)} vs. same deposits in {name}",
         tone(twr - b_twr)),
    ]
items += [
    ("Volatility (ann.)", pct(stats.volatility, signed=False, decimals=1) if stats.volatility is not None else "n/a",
     f"{stats.days} trading days"),
    ("Max drawdown", pct(stats.max_drawdown, decimals=1), f"worst day {pct(stats.worst_day, decimals=1)}", "loss"),
]
if stats.beta is not None:
    items.append((f"Beta vs. {name}", f"{stats.beta:.2f}", f"correlation {stats.correlation:.2f}"))
stat_strip(items)

if have_bench:
    verb = "ahead of" if twr >= b_twr else "behind"
    st.markdown(
        f'<div class="note">Since {hist.index[0]:%b %d, %Y} the account is <b>{pct(twr)}</b> time-weighted, '
        f'<b>{abs(twr - b_twr) * 100:.1f} pp {verb}</b> {name}. Replaying every deposit into {name} would have '
        f'left you with <b>{money(bench_val.iloc[-1], 0)}</b> versus <b>{money(acct_now, 0)}</b> today.'
        + (f" With only {stats.days} trading days of history, volatility and beta are indicative, not conclusive."
           if stats.days < 250 else "") + "</div>", unsafe_allow_html=True)

# --- value vs. same-deposit benchmark ----------------------------------------------------------------
st.subheader("Account vs. the same deposits in " + name if have_bench else "Account value")
fig = go.Figure()
fig.add_trace(go.Scatter(x=hist.index, y=hist["net_contributions"], name="Contributions",
                         line=dict(color=MUTED, width=1.2, dash="dot", shape="hv"),
                         hovertemplate="%{y:$,.0f}<extra>Contributions</extra>"))
if have_bench:
    fig.add_trace(go.Scatter(x=bench_val.index, y=bench_val, name=f"{name} (same deposits)",
                             line=dict(color=AMBER, width=1.8), hovertemplate="%{y:$,.0f}<extra>" + name + "</extra>"))
fig.add_trace(go.Scatter(x=hist.index, y=hist["value"], name="Your account", line=dict(color=ACCENT, width=2.2),
                         hovertemplate="%{y:$,.0f}<extra>Account</extra>"))
fig.update_layout(hovermode="x unified")
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
st.plotly_chart(style_fig(fig, 340), width="stretch", config={"displayModeBar": False})

# --- drawdown + monthly returns ----------------------------------------------------------------------
left, right = st.columns(2, gap="large")
with left:
    st.subheader("Drawdown")
    dd = go.Figure()
    dd.add_trace(go.Scatter(x=idx.index, y=A.drawdown(idx), name="Account", fill="tozeroy",
                            line=dict(color="#f87171", width=1.5), fillcolor="rgba(248,113,113,0.18)",
                            hovertemplate="%{y:.1%}<extra>Account</extra>"))
    if have_bench:
        dd.add_trace(go.Scatter(x=bench_idx.index, y=A.drawdown(bench_idx), name=name,
                                line=dict(color=AMBER, width=1.2, dash="dot"), hovertemplate="%{y:.1%}<extra>" + name + "</extra>"))
    dd.update_layout(hovermode="x unified")
    dd.update_yaxes(tickformat=".0%")
    st.plotly_chart(style_fig(dd, 300), width="stretch", config={"displayModeBar": False})

with right:
    st.subheader("Monthly returns")
    grid = A.monthly_returns(idx)
    if grid.empty:
        st.caption("No monthly data yet.")
    else:
        z = grid.values * 100
        text = [[f"{v:+.1f}" if pd.notna(v) else "" for v in row] for row in z]
        hm = go.Figure(go.Heatmap(z=z, x=MONTHS, y=[str(y) for y in grid.index], text=text, texttemplate="%{text}",
                                  textfont=dict(size=11, color="#e5e7eb"), zmid=0, showscale=False, xgap=3, ygap=3,
                                  colorscale=[[0, "#7f1d1d"], [0.5, "#111a2e"], [1, "#14532d"]],
                                  hovertemplate="%{y} %{x}: %{z:+.2f}%<extra></extra>"))
        hm.update_yaxes(autorange="reversed", type="category")
        st.plotly_chart(style_fig(hm, 300, legend=False), width="stretch", config={"displayModeBar": False})

# --- correlation + statistics ------------------------------------------------------------------------
left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("How your holdings move together")
    h = snap.holdings
    closes = snap.closes()
    cols = {r["Ticker"]: r["Symbol"] for _, r in h.iterrows() if r["Ticker"] in closes.columns}
    corr = A.correlation_matrix(closes[list(cols)].rename(columns=cols)) if len(cols) >= 2 else pd.DataFrame()
    if corr.empty:
        st.caption("Needs at least two holdings with price history.")
    else:
        cm = go.Figure(go.Heatmap(z=corr.values, x=corr.columns, y=corr.index, zmin=-1, zmax=1, xgap=2, ygap=2,
                                  text=[[f"{v:.2f}" for v in row] for row in corr.values], texttemplate="%{text}",
                                  textfont=dict(size=10), colorscale=[[0, "#1d4ed8"], [0.5, "#111a2e"], [1, "#dc2626"]],
                                  showscale=False, hovertemplate="%{y} / %{x}: %{z:.2f}<extra></extra>"))
        cm.update_yaxes(autorange="reversed")
        st.plotly_chart(style_fig(cm, 330, legend=False), width="stretch", config={"displayModeBar": False})
        st.caption("Daily-return correlation. Red = move together (less diversification), blue = offset each other.")

with right:
    st.subheader("Risk statistics")
    rows = [
        ["Total return (TWR)", toned(pct(stats.total_return), stats.total_return)],
        ["Annualised return", pct(stats.annualised_return, decimals=1) if stats.annualised_return is not None else "n/a"],
        ["Volatility (ann.)", pct(stats.volatility, signed=False, decimals=1) if stats.volatility is not None else "n/a"],
        ["Sharpe ratio (rf = 0)", f"{stats.sharpe:.2f}" if stats.sharpe is not None else "n/a"],
        ["Max drawdown", toned(pct(stats.max_drawdown, decimals=1), stats.max_drawdown)],
        ["Best day", toned(pct(stats.best_day, decimals=2), stats.best_day)],
        ["Worst day", toned(pct(stats.worst_day, decimals=2), stats.worst_day)],
    ]
    if stats.beta is not None:
        rows += [[f"Beta vs. {name}", f"{stats.beta:.2f}"], [f"Correlation vs. {name}", f"{stats.correlation:.2f}"]]
    table_html(["Metric", "Value"], rows)
    st.caption("Annualised figures extrapolate a short history; treat them as indicative.")
