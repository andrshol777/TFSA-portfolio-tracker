import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tfsa import analytics as A
from tfsa import db
from views.common import (MUTED, empty_state, money, page_header, pct, price_badge, snapshot, stat_strip, style_fig,
                          table_html, toned)

ACCENT = "#60a5fa"

snap = snapshot()
badge, kind = price_badge(snap)
page_header("Planner", "Project where the account could go, and see which trades bring it back to your target mix.",
            badge, kind)

if snap.txns.empty:
    empty_state()
    st.stop()


@st.cache_data(show_spinner=False)
def _fan(start_value: float, contrib: tuple, ret: float, vol: float):
    fan = A.monte_carlo(start_value, np.array(contrib), ret, vol, n_paths=3000)
    return fan, fan.attrs["terminal"]


projection, rebalance = st.tabs(["Projection", "Rebalance"])

# =========================================================================== projection
with projection:
    c = st.columns(4)
    monthly = c[0].number_input("Monthly contribution ($)", 0, 20000, 500, 50)
    years = c[1].slider("Years", 1, 40, 10)
    ret = c[2].slider("Expected return (%/yr)", 0.0, 12.0, 6.0, 0.5) / 100
    vol = c[3].slider("Volatility (%/yr)", 3.0, 35.0, 14.0, 0.5,
                      help="Global equities have historically run around 14-16%.") / 100
    c = st.columns([1, 1, 2])
    target = c[0].number_input("Goal ($)", 1000, 5_000_000, 100_000, 5_000)
    respect = c[1].toggle("Respect TFSA room", True,
                          help="Cap contributions at your available room, which refills each Jan 1.")

    months = years * 12
    contrib = A.contribution_schedule(months, monthly, snap.room.room_now, respect_room=respect,
                                      overrides=snap.settings.limit_overrides)
    fan, terminal = _fan(float(snap.total_value), tuple(contrib), ret, vol)
    x = pd.date_range(pd.Timestamp.today().normalize(), periods=months + 1, freq="MS")
    hit = A.goal_probability(terminal, target)
    median, lo, hi = fan["p50"].iloc[-1], fan["p5"].iloc[-1], fan["p95"].iloc[-1]
    contributed = fan["contributed"].iloc[-1]

    stat_strip([
        (f"Median in {years} yrs", money(median, 0), f"{money(median - contributed, 0, signed=True)} growth on contributions"),
        ("90% range", f"${lo / 1000:,.0f}k – ${hi / 1000:,.0f}k", f"{money(lo, 0)} to {money(hi, 0)}"),
        (f"Chance of {money(target, 0)}", pct(hit, signed=False, decimals=0), "across 3,000 simulated paths",
         "gain" if hit >= 0.5 else "loss"),
        ("Total contributed", money(contributed, 0), "incl. today's value"),
    ])
    if respect and contrib.sum() < monthly * months - 1:
        st.caption(f"TFSA room caps contributions: you'd add {money(contrib.sum(), 0)} of the "
                   f"{money(monthly * months, 0)} planned.")

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x, y=fan["p95"], line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=fan["p5"], fill="tonexty", fillcolor="rgba(96,165,250,0.10)", line=dict(width=0),
                             name="5th–95th percentile", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=fan["p75"], line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=fan["p25"], fill="tonexty", fillcolor="rgba(96,165,250,0.22)", line=dict(width=0),
                             name="25th–75th percentile", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=fan["p50"], name="Median", line=dict(color=ACCENT, width=2.4),
                             hovertemplate="%{y:$,.0f}<extra>Median</extra>"))
    fig.add_trace(go.Scatter(x=x, y=fan["contributed"], name="Contributed", line=dict(color=MUTED, width=1.4, dash="dot"),
                             hovertemplate="%{y:$,.0f}<extra>Contributed</extra>"))
    fig.add_hline(y=target, line=dict(color="#fbbf24", width=1, dash="dash"), annotation_text="Goal",
                  annotation_font_color="#fbbf24", annotation_position="top left")
    fig.update_yaxes(tickprefix="$", tickformat=",.0f")
    st.plotly_chart(style_fig(fig, 380), width="stretch", config={"displayModeBar": False})
    st.caption("Illustrative, not a forecast: monthly returns are drawn from a normal distribution with the drift and "
               "volatility above. Real markets have fatter tails and long slumps.")

# =========================================================================== rebalance
with rebalance:
    h = snap.holdings
    if h.empty:
        st.info("No open positions to rebalance.")
        st.stop()

    saved = db.get_setting("targets", {}) or {}
    d = h.sort_values("Market value (CAD)", ascending=False)
    now = (d["Market value (CAD)"] / d["Market value (CAD)"].sum() * 100).round(1)
    editor = pd.DataFrame({
        "Symbol": d["Symbol"].values,
        "Current %": now.values,
        "Target %": [float(saved.get(s, n)) for s, n in zip(d["Symbol"], now)],
    })
    left, right = st.columns([2, 3], gap="large")
    with left:
        st.markdown("**Target allocation**")
        edited = st.data_editor(
            editor, hide_index=True, width="stretch", disabled=["Symbol", "Current %"], key="targets_editor",
            column_config={"Current %": st.column_config.NumberColumn(format="%.1f%%"),
                           "Target %": st.column_config.NumberColumn(format="%.1f%%", min_value=0.0, max_value=100.0,
                                                                      step=0.5)})
        total_t = float(edited["Target %"].sum())
        if abs(total_t - 100) > 0.05:
            st.warning(f"Targets add up to {total_t:.1f}%. They're scaled to 100% in the plan.")
        if st.button("Save targets", icon=":material/save:"):
            db.set_setting("targets", {s: float(t) for s, t in zip(edited["Symbol"], edited["Target %"])})
            st.toast("Targets saved")
    with right:
        st.markdown("**Plan**")
        c = st.columns([1, 2])
        new_cash = c[0].number_input("Cash to invest ($)", 0.0, 1_000_000.0, float(round(max(snap.cash, 0.0), 0)), 50.0)
        mode = c[1].radio("Mode", ["Buy only (no selling)", "Full rebalance"], horizontal=True,
                          help="Buy-only spends new cash on the most underweight holdings, so nothing is sold: no "
                               "realized gains to track and no 1.5% FX fee on US names.")
        plan = A.rebalance_plan(
            {r["Symbol"]: float(r["Market value (CAD)"]) for _, r in d.iterrows()},
            {r["Symbol"]: float(r["Market value (CAD)"]) / float(r["Quantity"]) for _, r in d.iterrows()},
            dict(zip(edited["Symbol"], edited["Target %"])), new_cash, allow_sells=mode.startswith("Full"))
        rows = []
        for _, r in plan.iterrows():
            tr = r["trade"]
            action = "Buy" if tr > 0.5 else ("Sell" if tr < -0.5 else "Hold")
            rows.append([
                f'<span class="sym">{r["symbol"]}</span>',
                f'{r["weight_now"] * 100:.1f}%',
                f'{r["weight_target"] * 100:.1f}%',
                f'{round(r["drift"] * 100, 1) + 0.0:+.1f} pp',
                toned(f"{action} {money(abs(tr), 0)}", tr) if action != "Hold" else "—",
                f'{abs(r["shares"]):.2f}' if action != "Hold" and pd.notna(r["shares"]) else "",
                f'{r["weight_after"] * 100:.1f}%',
            ])
        table_html(["Holding", "Now", "Target", "Drift", "Trade", "≈ Shares", "After"], rows)
        spent = plan["trade"].clip(lower=0).sum()
        st.caption(f"Buys {money(spent, 0)}"
                   + (f", sells {money(-plan['trade'].clip(upper=0).sum(), 0)}" if mode.startswith("Full") else "")
                   + ". Shares use the latest CAD price; fractional shares are supported at Wealthsimple.")
