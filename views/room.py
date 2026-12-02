from datetime import date

import plotly.graph_objects as go
import streamlit as st

from tfsa import db
from tfsa.constants import TFSA_FIRST_YEAR
from views.common import MUTED, SERIES, data_changed, kpi, money, page_header, snapshot, style_fig

snap = snapshot()
room = snap.room
s = snap.settings
yr = date.today().year

page_header("Contribution room", "Tracked under CRA rules: annual limit + unused room + last year's withdrawals.",
            "anchored to CRA" if room.anchored else "computed from history", "live" if room.anchored else "")

if not s.birth_year and not room.anchored:
    st.warning("Set your birth year (or a CRA anchor) below — room only starts accruing the year you turn 18.",
               icon=":material/cake:")

c = st.columns(4)
with c[0]:
    over = room.room_now < 0
    kpi("Room available now", money(room.room_now), "over-contributed" if over else f"as of {date.today():%b %d, %Y}",
        "loss" if over else "gain", hero=True)
with c[1]:
    kpi(f"Contributed in {yr}", money(room.contributed_this_year), "deposits (counts against room)")
with c[2]:
    kpi(f"Withdrawn in {yr}", money(room.withdrawn_this_year), f"returns as room on Jan 1, {yr + 1}")
with c[3]:
    kpi(f"Room on Jan 1, {yr + 1}", money(room.next_year_room), "estimated")

if room.excess_now > 0 or room.penalty_total > 0:
    st.error(f"**Over-contribution.** Current excess {money(room.excess_now)}. CRA taxes 1% per month on the "
             f"highest excess in each month. Estimated tax: **{money(room.penalty_total)}**. Withdraw the excess "
             "to stop it growing (that withdrawal won't be added back next year).", icon=":material/warning:")
    st.dataframe(room.penalties.rename(columns={"month": "Month", "highest_excess": "Highest excess", "tax": "1% tax"}),
                 hide_index=True, column_config={"Highest excess": st.column_config.NumberColumn(format="dollar"),
                                                 "1% tax": st.column_config.NumberColumn(format="dollar")})

for n in room.notes:
    st.info(n, icon=":material/info:")

y = room.years
if not y.empty:
    st.subheader("Year by year")
    fig = go.Figure()
    fig.add_trace(go.Bar(name="Room on Jan 1", x=y["Year"], y=y["Room on Jan 1"],
                         marker=dict(color="#334155", cornerradius=4),
                         hovertemplate="%{x}: %{y:$,.0f} room on Jan 1<extra></extra>"))
    fig.add_trace(go.Bar(name="Contributions", x=y["Year"], y=y["Contributions"],
                         marker=dict(color=SERIES[0], cornerradius=4),
                         hovertemplate="%{x}: %{y:$,.0f} contributed<extra></extra>"))
    fig.add_trace(go.Bar(name="Withdrawals", x=y["Year"], y=y["Withdrawals"],
                         marker=dict(color=SERIES[1], cornerradius=4),
                         hovertemplate="%{x}: %{y:$,.0f} withdrawn<extra></extra>"))
    fig.add_trace(go.Scatter(name="Room remaining", x=y["Year"], y=y["Room remaining"], mode="lines+markers",
                             line=dict(color=MUTED, width=2), marker=dict(size=8),
                             hovertemplate="%{x}: %{y:$,.0f} left<extra></extra>"))
    fig.update_layout(barmode="group", bargap=0.25, bargroupgap=0.08, hovermode="x")
    fig.update_xaxes(dtick=1)
    fig.update_yaxes(tickprefix="$", tickformat=",.0f")
    st.plotly_chart(style_fig(fig, 340), width="stretch")

    tbl = y.drop(columns=["Limit estimated"]).sort_values("Year", ascending=False)
    money_cols = [c for c in tbl.columns if c != "Year"]
    st.dataframe(tbl, hide_index=True, width="stretch",
                 column_config={"Year": st.column_config.NumberColumn(format="%d"),
                                **{c: st.column_config.NumberColumn(format="dollar") for c in money_cols}})
    total_limits = y["Annual limit"].fillna(0).sum()
    st.caption(f"Cumulative dollar limits counted: {money(total_limits, 0)}. Blank cells in the first row mean the "
               "year started from your CRA anchor.")

st.subheader("Make it match CRA")
with st.form("room_settings"):
    c = st.columns(3)
    by = c[0].number_input("Birth year", min_value=1900, max_value=yr, value=int(s.birth_year or 2000), step=1,
                           help="Room starts in the year you turn 18 (or 2009, whichever is later), "
                                "if you were a Canadian resident with a SIN.")
    use_anchor = c[1].toggle("Anchor to CRA My Account", value=room.anchored,
                             help="Use this if you have (or had) TFSAs outside this app.")
    count_tr = c[2].toggle("Count transfers as contributions", value=s.count_transfers,
                           help="Leave OFF for direct institution-to-institution TFSA transfers — those don't "
                                "use room. Turn ON only if your 'transfers' were really deposits.")
    c = st.columns(3)
    ay = c[0].number_input("Anchor: room on Jan 1 of year", min_value=TFSA_FIRST_YEAR, max_value=yr,
                           value=int(s.anchor_year or yr), step=1)
    ar = c[1].number_input("Anchor: CRA contribution room ($)", min_value=0.0,
                           value=float(s.anchor_room or 0.0), step=100.0)
    c[2].markdown("<div class='subtle' style='padding-top:1.8rem'>CRA My Account → Tax-free savings account → "
                  "\"TFSA contribution room on January 1\".</div>", unsafe_allow_html=True)
    if st.form_submit_button("Save", type="primary"):
        db.set_setting("birth_year", int(by))
        db.set_setting("count_transfers", bool(count_tr))
        db.set_setting("anchor_year", int(ay) if use_anchor else None)
        db.set_setting("anchor_room", float(ar) if use_anchor else None)
        data_changed()
        st.rerun()

with st.expander("How the rules work"):
    st.markdown("""
- **New room every Jan 1** — the annual dollar limit (\\$7,000 for 2024–2026), starting the year you turn 18.
- **Unused room carries forward** indefinitely.
- **Withdrawals come back next year**, not the same year. Re-depositing money you withdrew this year uses *new* room.
- **Over-contributing** costs 1% per month on the highest excess in each month. A withdrawal that only
  removes an excess is not added back the following year.
- **Direct transfers** between your own TFSAs (e.g. another bank → Wealthsimple) don't touch room.
- CRA's My Account figure for Jan 1 can lag because institutions report contributions by end of February, so
  this app's own count of this year's activity is usually more current.
""")
