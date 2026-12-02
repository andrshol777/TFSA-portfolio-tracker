import plotly.graph_objects as go
import streamlit as st

from views.common import (GAIN, LOSS, SERIES, empty_state, kpi, money, page_header, pct, price_badge,
                          snapshot, style_fig, tone)

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Holdings", "Adjusted cost base uses the Canadian average-cost method, in CAD, FX fees included.",
            badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()

h = snap.holdings
if h.empty:
    st.info("No open positions.")
    st.stop()

usd = h[h["Currency"] == "USD"]
c = st.columns(4)
with c[0]:
    kpi("Invested value", money(snap.invested_value), f"{len(h)} positions")
with c[1]:
    kpi("Total ACB", money(h["ACB (CAD)"].sum()), "what you paid, in CAD")
with c[2]:
    kpi("Unrealized", money(snap.unrealized, signed=True),
        pct(snap.unrealized / h["ACB (CAD)"].sum()) if h["ACB (CAD)"].sum() else None, tone(snap.unrealized))
with c[3]:
    liq_gap = (usd["Market value (CAD)"] - usd["Liquidation value (CAD)"]).sum()
    kpi("USD exposure", money(usd["Market value (CAD)"].sum()),
        f"{money(liq_gap)} FX fee to sell it all" if liq_gap else "no USD-account conversions")

st.write("")
show = h[["Symbol", "Name", "Currency", "Quantity", "ACB / share", "ACB (CAD)", "Price", "Market value (CAD)",
          "Unrealized (CAD)", "Unrealized %", "Day change (CAD)", "Weight", "Dividends (CAD)", "FX fees (CAD)"]].copy()
show["Unrealized %"] = show["Unrealized %"] * 100
show["Weight"] = show["Weight"] * 100
st.dataframe(
    show, hide_index=True, width="stretch",
    column_config={
        "Quantity": st.column_config.NumberColumn(format="%.4f"),
        "ACB / share": st.column_config.NumberColumn("ACB/share (CAD)", format="$%.4f"),
        "ACB (CAD)": st.column_config.NumberColumn(format="dollar"),
        "Price": st.column_config.NumberColumn("Price (local)", format="%.2f",
                                               help="In the security's trading currency"),
        "Market value (CAD)": st.column_config.NumberColumn(format="dollar"),
        "Unrealized (CAD)": st.column_config.NumberColumn(format="dollar"),
        "Unrealized %": st.column_config.NumberColumn(format="%.2f%%"),
        "Day change (CAD)": st.column_config.NumberColumn(format="dollar"),
        "Weight": st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=100),
        "Dividends (CAD)": st.column_config.NumberColumn(format="dollar"),
        "FX fees (CAD)": st.column_config.NumberColumn(format="dollar"),
    },
)

left, right = st.columns(2, gap="large")
with left:
    st.subheader("Unrealized gain by position")
    d = h.dropna(subset=["Unrealized (CAD)"]).sort_values("Unrealized (CAD)")
    fig = go.Figure(go.Bar(
        x=d["Unrealized (CAD)"], y=d["Symbol"], orientation="h",
        marker=dict(color=[GAIN if v >= 0 else LOSS for v in d["Unrealized (CAD)"]], cornerradius=4),
        text=[f"{money(v, signed=True)} ({pct(p)})" for v, p in zip(d["Unrealized (CAD)"], d["Unrealized %"])],
        textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: %{text}<extra></extra>"))
    lo, hi = min(d["Unrealized (CAD)"].min(), 0), max(d["Unrealized (CAD)"].max(), 0)
    pad = (hi - lo) * 0.45 or 1
    fig.update_xaxes(tickprefix="$", tickformat=",.0f", range=[lo - (pad if lo < 0 else 0), hi + pad])
    st.plotly_chart(style_fig(fig, 80 + 46 * len(d), legend=False), width="stretch")

with right:
    st.subheader("Cost vs. market value")
    d = h.dropna(subset=["Market value (CAD)"])
    fig = go.Figure()
    fig.add_trace(go.Bar(name="ACB", x=d["Symbol"], y=d["ACB (CAD)"], marker=dict(color="#475569", cornerradius=4),
                         hovertemplate="%{x} ACB: %{y:$,.2f}<extra></extra>"))
    fig.add_trace(go.Bar(name="Market value", x=d["Symbol"], y=d["Market value (CAD)"],
                         marker=dict(color=SERIES[0], cornerradius=4),
                         hovertemplate="%{x} value: %{y:$,.2f}<extra></extra>"))
    fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.08)
    fig.update_yaxes(tickprefix="$", tickformat=",.0f")
    st.plotly_chart(style_fig(fig, max(300, 60 + 46 * len(h))), width="stretch")

st.subheader("Position detail")
sym = st.selectbox("Position", h["Symbol"].tolist(), label_visibility="collapsed")
row = h[h["Symbol"] == sym].iloc[0]
pos = snap.state.positions[sym]
c = st.columns(5)
c[0].metric("Shares", f"{row['Quantity']:,.4f}")
c[1].metric("ACB / share (CAD)", money(row["ACB / share"], 4))
c[2].metric("Breakeven price", f"{row['ACB / share'] / (snap.fx if row['Currency'] == 'USD' else 1):,.2f} {row['Currency']}",
            help="ACB per share converted at today's USD/CAD rate (before the FX fee to sell)")
c[3].metric("Realized on this name", money(pos.realized, signed=True))
c[4].metric("Yahoo ticker", row["Ticker"])
tx = snap.txns[snap.txns["symbol"] == sym][["date", "type", "quantity", "price", "currency", "fx_rate", "amount",
                                            "description"]].sort_values("date", ascending=False)
tx["date"] = tx["date"].dt.date
st.dataframe(tx, hide_index=True, width="stretch",
             column_config={"amount": st.column_config.NumberColumn("cash (settle ccy)", format="dollar"),
                            "price": st.column_config.NumberColumn(format="%.4f"),
                            "quantity": st.column_config.NumberColumn(format="%.4f"),
                            "fx_rate": st.column_config.NumberColumn("FX rate", format="%.4f")})
