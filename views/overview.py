from html import escape

import plotly.graph_objects as go
import streamlit as st

from views.common import (MUTED, commentary, empty_state, money, page_header, pct, price_badge, snapshot,
                          stat_strip, style_fig, table_html, tone, toned)

ACCENT = "#60a5fa"

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Portfolio overview", None, badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()

s = snap.state
total, ret, room, h = snap.total_value, snap.total_return, snap.room, snap.holdings
ret_pct = ret / s.net_contributions if s.net_contributions > 0 else None

# --- headline figures ---------------------------------------------------------------------------------
over = room.room_now < 0
stat_strip([
    ("Total value", money(total), f"{money(snap.day_change, signed=True)} today", tone(snap.day_change)),
    ("Total return", money(ret, signed=True), pct(ret_pct) + " on contributions" if ret_pct is not None else None,
     tone(ret)),
    ("Net contributions", money(s.net_contributions, 0), f"{money(s.deposits, 0)} in · {money(s.withdrawals, 0)} out"),
    ("Annualised (MWR)", pct(snap.mwr, decimals=1) if snap.mwr is not None else "n/a", "money-weighted, XIRR",
     tone(snap.mwr)),
    ("Contribution room", money(room.room_now, 0), "over limit" if over else "remaining, CRA rules",
     "loss" if over else ""),
])

notes = commentary(snap)
if notes:
    st.markdown('<div class="note"><ul>' + "".join(f"<li>{n}</li>" for n in notes) + "</ul></div>",
                unsafe_allow_html=True)

if over:
    st.error(f"You are over your TFSA limit by {money(-room.room_now)}. CRA charges 1% per month on the highest "
             f"excess in each month until it's withdrawn. Estimated tax so far: {money(room.penalty_total)}.",
             icon=":material/warning:")

# --- performance chart + return attribution ----------------------------------------------------------
left, right = st.columns([5, 3], gap="large")

with left:
    st.subheader("Account value vs. contributions")
    with st.spinner("Loading price history…"):
        hist = snap.history()
    if hist.empty:
        st.info("Price history unavailable (offline?). Figures above use the last saved prices.")
    else:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=hist.index, y=hist["net_contributions"], name="Net contributions",
                                 line=dict(color=MUTED, width=1.5, dash="dot", shape="hv"),
                                 hovertemplate="%{y:$,.0f}<extra>Contributions</extra>"))
        fig.add_trace(go.Scatter(x=hist.index, y=hist["value"], name="Account value",
                                 line=dict(color=ACCENT, width=2), fill="tonexty", fillcolor="rgba(96,165,250,0.08)",
                                 hovertemplate="%{y:$,.0f}<extra>Value</extra>"))
        fig.update_layout(hovermode="x unified")
        fig.update_xaxes(rangeselector=dict(
            buttons=[dict(count=1, label="1M", step="month", stepmode="backward"),
                     dict(count=6, label="6M", step="month", stepmode="backward"),
                     dict(count=1, label="YTD", step="year", stepmode="todate"),
                     dict(step="all", label="All")],
            bgcolor="rgba(0,0,0,0)", activecolor="#1f2a44", font=dict(color="#cbd5e1", size=11),
            x=1, xanchor="right", y=1.1))
        fig.update_yaxes(tickprefix="$", tickformat=",.0f")
        st.plotly_chart(style_fig(fig, 330), width="stretch", config={"displayModeBar": False})

with right:
    st.subheader("Return attribution")
    parts = [("Unrealized gains", snap.unrealized), ("Realized gains", s.realized), ("Dividends", s.dividends),
             ("Interest", s.interest), ("US withholding tax", -s.withholding), ("Fees", -s.fees), ("Other", s.other)]
    rows = [[k, toned(money(v, signed=True), v)] for k, v in parts if abs(v) >= 0.005]
    table_html(["Source", "CAD"], rows, ["Total return", toned(money(ret, signed=True), ret)])
    st.caption(f"Cash {money(snap.cash)} · FX fees paid {money(s.fx_fees)} (already inside ACB)")

# --- positions ---------------------------------------------------------------------------------------
st.subheader("Positions")
if h.empty:
    st.caption("No open positions.")
else:
    d = h.sort_values("Market value (CAD)", ascending=False)
    rows = []
    for _, r in d.iterrows():
        mv = r["Market value (CAD)"]
        w = mv / total * 100 if total else 0
        day = r["Day change (CAD)"]
        prev = mv - day if day == day else None
        day_pct = day / prev if prev else None
        name = escape(str(r["Name"] or ""))[:38]
        rows.append([
            f'<span class="sym">{escape(r["Symbol"])}</span><span class="sub">{name}</span>',
            f'<span class="wbar" style="width:{max(w * 1.4, 2):.0f}px"></span>{w:.1f}%',
            money(mv),
            toned(money(r["Unrealized (CAD)"], signed=True), r["Unrealized (CAD)"]),
            toned(pct(r["Unrealized %"]), r["Unrealized %"]),
            toned(pct(day_pct), day_pct) if day_pct is not None else "—",
        ])
    if snap.cash > 0.5:
        rows.append(['<span class="sym">Cash</span>',
                     f'<span class="wbar" style="width:{max(snap.cash / total * 140, 2):.0f}px;background:#475569"></span>'
                     f'{snap.cash / total * 100:.1f}%', money(snap.cash), "", "", ""])
    table_html(["Holding", "Weight", "Value", "Unrealized", "Return", "Day"], rows,
               ["Total", "100%", money(total), toned(money(snap.unrealized, signed=True), snap.unrealized),
                toned(pct(snap.unrealized / h["ACB (CAD)"].sum()), snap.unrealized), ""])

st.caption("All figures in CAD. Gains inside a TFSA are tax-free, but US dividends still lose 15% to withholding tax.")

if s.warnings:
    with st.expander(f"{len(s.warnings)} data warning(s)", icon=":material/info:"):
        for w in s.warnings:
            st.write("•", w)
