import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from views.common import (GAIN, LOSS, MUTED, SERIES, arrow, empty_state, kpi, money, page_header, pct,
                          price_badge, snapshot, style_fig, tone)

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Portfolio overview", "Everything in CAD. Market values use live Yahoo Finance quotes.", badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()

st_ = snap.state
total = snap.total_value
ret = snap.total_return
ret_pct = ret / st_.net_contributions if st_.net_contributions > 0 else None
mwr = snap.mwr
room = snap.room

c = st.columns([1.4, 1, 1, 1, 1])
with c[0]:
    kpi("Total value", money(total), f"{arrow(snap.day_change)}{money(snap.day_change, signed=True)} today",
        tone(snap.day_change), hero=True)
with c[1]:
    kpi("Net contributions", money(st_.net_contributions, 0),
        f"{money(st_.deposits, 0)} in · {money(st_.withdrawals, 0)} out")
with c[2]:
    kpi("Total return", money(ret, signed=True), f"{arrow(ret)}{pct(ret_pct)} on contributions", tone(ret))
with c[3]:
    kpi("Annualized (MWR)", pct(mwr) if mwr is not None else "—", "money-weighted, XIRR", tone(mwr),
        help_text="Internal rate of return on your actual deposit/withdrawal dates")
with c[4]:
    over = room.room_now < 0
    kpi("Contribution room", money(room.room_now, 0),
        "over-contributed!" if over else f"{room.start_year}–today · CRA rules", "loss" if over else "")

st.write("")
c = st.columns(5)
with c[0]:
    kpi("Unrealized", money(snap.unrealized, signed=True), f"on {money(snap.holdings['ACB (CAD)'].sum(), 0)} ACB"
        if not snap.holdings.empty else None, tone(snap.unrealized))
with c[1]:
    kpi("Realized", money(st_.realized, signed=True), "closed & trimmed positions", tone(st_.realized))
with c[2]:
    net_div = st_.dividends - st_.withholding
    kpi("Dividends (net)", money(net_div), f"{money(st_.withholding)} US tax withheld" if st_.withholding else "gross = net")
with c[3]:
    kpi("Cash", money(snap.cash), " · ".join(f"{k} {money(v)}" for k, v in st_.cash.items() if v) or "—")
with c[4]:
    kpi("FX fees paid", money(st_.fx_fees), f"est. at {snap.settings.fx_fee * 100:.1f}% on USD trades")

if room.room_now < 0:
    st.error(f"You are over your TFSA limit by {money(-room.room_now)}. CRA charges 1% per month on the "
             f"highest excess in each month until it's withdrawn. Estimated tax so far: {money(room.penalty_total)}.",
             icon=":material/warning:")

st.write("")
left, right = st.columns([2, 1], gap="large")

with left:
    st.subheader("Value vs. money put in")
    with st.spinner("Loading price history…"):
        hist = snap.history()
    if hist.empty:
        st.info("Price history unavailable (offline?). Totals above use cached prices.")
    else:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=hist.index, y=hist["net_contributions"], name="Net contributions",
                                 line=dict(color=MUTED, width=2, dash="dot", shape="hv"),
                                 hovertemplate="%{y:$,.0f}<extra>Net contributions</extra>"))
        fig.add_trace(go.Scatter(x=hist.index, y=hist["value"], name="Account value",
                                 line=dict(color=SERIES[0], width=2), fill="tonexty",
                                 fillcolor="rgba(51,140,237,0.10)",
                                 hovertemplate="%{y:$,.0f}<extra>Account value</extra>"))
        fig.update_layout(hovermode="x unified")
        fig.update_xaxes(rangeselector=dict(
            buttons=[dict(count=1, label="1M", step="month", stepmode="backward"),
                     dict(count=6, label="6M", step="month", stepmode="backward"),
                     dict(count=1, label="YTD", step="year", stepmode="todate"),
                     dict(count=1, label="1Y", step="year", stepmode="backward"),
                     dict(step="all", label="All")],
            bgcolor="#111a2e", activecolor="#1f2a44", font=dict(color="#cbd5e1"), x=1, xanchor="right", y=1.08))
        fig.update_yaxes(tickprefix="$", tickformat=",.0f")
        st.plotly_chart(style_fig(fig, 380), width="stretch")

with right:
    st.subheader("Allocation")
    h = snap.holdings.dropna(subset=["Market value (CAD)"])
    alloc = h[["Symbol", "Market value (CAD)"]].rename(columns={"Market value (CAD)": "v"})
    if len(alloc) > 7:
        top = alloc.iloc[:6]
        alloc = pd.concat([top, pd.DataFrame([{"Symbol": "Other", "v": alloc.iloc[6:]["v"].sum()}])])
    if snap.cash > 0.5:
        alloc = pd.concat([alloc, pd.DataFrame([{"Symbol": "Cash", "v": snap.cash}])])
    if alloc.empty:
        st.caption("No priced holdings.")
    else:
        colors = [SERIES[i % len(SERIES)] if s != "Cash" else "#475569" for i, s in enumerate(alloc["Symbol"])]
        fig = go.Figure(go.Pie(labels=alloc["Symbol"], values=alloc["v"], hole=0.62, sort=False,
                               marker=dict(colors=colors, line=dict(color="#0b1220", width=2)),
                               textinfo="percent", textposition="inside", insidetextorientation="horizontal",
                               textfont=dict(color="#ffffff"),
                               hovertemplate="%{label}<br>%{value:$,.2f}<br>%{percent}<extra></extra>"))
        fig.add_annotation(text=f"<b>{money(total, 0)}</b><br><span style='font-size:11px;color:#94a3b8'>total</span>",
                           showarrow=False, font=dict(size=16, color="#e5e7eb"))
        fig = style_fig(fig, 380)
        fig.update_layout(legend=dict(orientation="v", x=1.02, y=0.5, yanchor="middle", xanchor="left"),
                          uniformtext=dict(minsize=10, mode="hide"))
        st.plotly_chart(fig, width="stretch")

st.subheader("Where the return came from")
parts = [("Unrealized", snap.unrealized), ("Realized", st_.realized), ("Dividends", st_.dividends),
         ("Interest", st_.interest), ("US withholding", -st_.withholding), ("Fees", -st_.fees),
         ("Other", st_.other)]
parts = [(k, v) for k, v in parts if abs(v) >= 0.005]
fig = go.Figure(go.Waterfall(
    orientation="v", x=[k for k, _ in parts] + ["Total return"], measure=["relative"] * len(parts) + ["total"],
    y=[v for _, v in parts] + [0], text=[money(v, signed=True) for _, v in parts] + [money(ret, signed=True)],
    textposition="outside", connector=dict(line=dict(color="#334155", width=1)),
    increasing=dict(marker=dict(color=GAIN)), decreasing=dict(marker=dict(color=LOSS)),
    totals=dict(marker=dict(color=SERIES[0])),
    hovertemplate="%{x}: %{text}<extra></extra>"))
fig.update_yaxes(tickprefix="$", tickformat=",.0f")
st.plotly_chart(style_fig(fig, 300, legend=False), width="stretch")
st.caption("FX fees aren't a separate bar: they're already inside the cost base (ACB) of your USD holdings. "
           "Gains in a TFSA are tax-free, but US dividends still lose 15% to withholding tax.")

if st_.warnings:
    with st.expander(f"{len(st_.warnings)} data warning(s)", icon=":material/info:"):
        for w in st_.warnings:
            st.write("•", w)
