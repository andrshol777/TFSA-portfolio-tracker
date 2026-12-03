import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tfsa import analytics as A
from views.common import (SERIES, empty_state, money, page_header, pct, price_badge, snapshot, stat_strip, style_fig,
                          table_html)

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Income", "Dividends and interest, net of US withholding tax. Inside a TFSA this income is tax-free.",
            badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()

inc = A.dividend_income(snap.txns)
monthly, by_sym = inc["monthly"], inc["by_symbol"]
if monthly.empty:
    st.info("No dividends or interest recorded yet.")
    st.stop()

h = snap.holdings
acb, value = float(h["ACB (CAD)"].sum()), snap.invested_value
stat_strip([
    ("Income, last 12 months", money(inc["ttm"]), "net of withholding"),
    ("Annual run-rate", money(inc["run_rate"], 0), "last 90 days × 4"),
    ("Yield on cost", pct(inc["ttm"] / acb, signed=False, decimals=2) if acb else "n/a", "trailing 12m ÷ ACB"),
    ("Yield on value", pct(inc["ttm"] / value, signed=False, decimals=2) if value else "n/a", "trailing 12m ÷ market value"),
    ("Income payers", str(inc["payers"]), f"{len(h)} open positions"),
])

# --- monthly income, stacked by source ---------------------------------------------------------------
st.subheader("Monthly income by source")
full = pd.date_range(monthly.index.min(), pd.Timestamp.today().normalize().replace(day=1), freq="MS")
monthly = monthly.reindex(full, fill_value=0.0)
order = monthly.sum().sort_values(ascending=False).index
fig = go.Figure()
for i, sym in enumerate(order):
    fig.add_trace(go.Bar(x=monthly.index, y=monthly[sym], name=sym, marker=dict(color=SERIES[i % len(SERIES)]),
                         hovertemplate="%{y:$,.2f}<extra>" + sym + "</extra>"))
fig.update_layout(barmode="stack", bargap=0.35, hovermode="x unified")
fig.update_xaxes(tickformat="%b %Y")
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
st.plotly_chart(style_fig(fig, 320), width="stretch", config={"displayModeBar": False})

# --- by holding --------------------------------------------------------------------------------------
st.subheader("By holding")
acb_by = h.set_index("Symbol")["ACB (CAD)"] if not h.empty else pd.Series(dtype=float)
rows = []
for sym, r in by_sym.iterrows():
    cost = acb_by.get(sym)
    rows.append([
        f'<span class="sym">{sym}</span>',
        str(int(r["payments"])),
        money(r["income"]),
        money(r["ttm"]),
        pct(r["ttm"] / cost, signed=False, decimals=2) if cost else "closed",
        f"{r['last']:%b %d, %Y}",
    ])
table_html(["Holding", "Payments", "All-time net", "Last 12m", "Yield on cost", "Last paid"], rows,
           ["Total", str(int(by_sym["payments"].sum())), money(by_sym["income"].sum()), money(by_sym["ttm"].sum()), "", ""])
st.caption("Run-rate extrapolates recent payments and ignores future changes in distributions or holdings. "
           "US-listed names lose 15% to withholding tax even in a TFSA; Canadian-listed ETFs don't.")
