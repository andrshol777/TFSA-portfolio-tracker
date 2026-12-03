import plotly.graph_objects as go
import streamlit as st

from views.common import (GAIN, LOSS, empty_state, money, page_header, pct, price_badge, snapshot, stat_strip,
                          style_fig, tone)

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Holdings", "Adjusted cost base (ACB) uses the Canadian average-cost method, in CAD, FX fees included.",
            badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()

h = snap.holdings
if h.empty:
    st.info("No open positions.")
    st.stop()

acb = h["ACB (CAD)"].sum()
usd = h[h["Currency"] == "USD"]
liq_gap = (usd["Market value (CAD)"] - usd["Liquidation value (CAD)"]).sum()
stat_strip([
    ("Invested value", money(snap.invested_value), f"{len(h)} positions"),
    ("Cost basis (ACB)", money(acb), "paid, in CAD"),
    ("Unrealized", money(snap.unrealized, signed=True), pct(snap.unrealized / acb) if acb else None,
     tone(snap.unrealized)),
    ("USD exposure", money(usd["Market value (CAD)"].sum()),
     f"{money(liq_gap)} FX fee to sell" if liq_gap else "no USD conversions"),
])

# --- table -------------------------------------------------------------------------------------------
show = h.sort_values("Market value (CAD)", ascending=False)[
    ["Symbol", "Currency", "Quantity", "ACB / share", "Price", "Market value (CAD)", "Unrealized (CAD)",
     "Unrealized %", "Weight"]].copy()
show["Unrealized %"] *= 100
show["Weight"] *= 100
st.dataframe(
    show, hide_index=True, width="stretch", height=min(60 + 36 * len(show), 460),
    column_config={
        "Currency": st.column_config.TextColumn("Ccy", width="small"),
        "Quantity": st.column_config.NumberColumn(format="%.4f"),
        "ACB / share": st.column_config.NumberColumn("ACB / share", format="$%.2f"),
        "Price": st.column_config.NumberColumn("Price (local)", format="%.2f",
                                               help="In the security's trading currency"),
        "Market value (CAD)": st.column_config.NumberColumn("Value", format="$%.2f"),
        "Unrealized (CAD)": st.column_config.NumberColumn("Unrealized", format="$%.2f"),
        "Unrealized %": st.column_config.NumberColumn("Return", format="%.1f%%"),
        "Weight": st.column_config.ProgressColumn("Weight", format="%.1f%%", min_value=0, max_value=100),
    },
)

# --- gain chart + position detail --------------------------------------------------------------------
left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("Unrealized gain by position")
    d = h.dropna(subset=["Unrealized (CAD)"]).sort_values("Unrealized (CAD)")
    fig = go.Figure(go.Bar(
        x=d["Unrealized (CAD)"], y=d["Symbol"], orientation="h",
        marker=dict(color=[GAIN if v >= 0 else LOSS for v in d["Unrealized (CAD)"]], cornerradius=3),
        text=[f"{money(v, 0, signed=True)}  ({pct(p, decimals=1)})" for v, p in
              zip(d["Unrealized (CAD)"], d["Unrealized %"])],
        textposition="outside", cliponaxis=False, hovertemplate="%{y}: %{text}<extra></extra>"))
    lo, hi = min(d["Unrealized (CAD)"].min(), 0), max(d["Unrealized (CAD)"].max(), 0)
    pad = (hi - lo) * 0.4 or 1
    fig.update_xaxes(tickprefix="$", tickformat=",.0f", range=[lo - (pad * 1.8 if lo < 0 else 0), hi + pad])
    st.plotly_chart(style_fig(fig, 70 + 34 * len(d), legend=False), width="stretch",
                    config={"displayModeBar": False})

with right:
    st.subheader("Position detail")
    sym = st.selectbox("Position", h["Symbol"].tolist(), label_visibility="collapsed")
    row = h[h["Symbol"] == sym].iloc[0]
    pos = snap.state.positions[sym]
    be = row["ACB / share"] / (snap.fx if row["Currency"] == "USD" else 1)
    a, b = st.columns(2)
    a.metric("Shares", f"{row['Quantity']:,.4f}")
    b.metric("ACB / share (CAD)", money(row["ACB / share"]))
    a.metric("Breakeven price", f"{be:,.2f} {row['Currency']}",
             help="ACB per share at today's USD/CAD rate, before the FX fee to sell")
    b.metric("Realized on this name", money(pos.realized, signed=True))
    st.caption(f"{row['Name']} · Yahoo ticker {row['Ticker']}")

tx = snap.txns[snap.txns["symbol"] == sym][["date", "type", "quantity", "price", "currency", "fx_rate", "amount",
                                            "description"]].sort_values("date", ascending=False)
tx["date"] = tx["date"].dt.date
with st.expander(f"{sym} transactions ({len(tx)})"):
    st.dataframe(tx, hide_index=True, width="stretch",
                 column_config={"amount": st.column_config.NumberColumn("cash (settle ccy)", format="dollar"),
                                "price": st.column_config.NumberColumn(format="%.4f"),
                                "quantity": st.column_config.NumberColumn(format="%.4f"),
                                "fx_rate": st.column_config.NumberColumn("FX rate", format="%.4f")})
