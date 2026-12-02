from datetime import date

import pandas as pd
import streamlit as st

from tfsa import db, market
from tfsa.constants import TFSA_LIMITS
from views.common import data_changed, load_sample, load_settings, page_header, refresh_prices

page_header("Settings", f"Data lives in a local SQLite file: {db.db_path()}")
s = load_settings()
yr = date.today().year

st.subheader("Fees & limits")
with st.form("general"):
    c = st.columns(3)
    fee = c[0].number_input("FX conversion fee (%)", min_value=0.0, max_value=5.0, value=s.fx_fee * 100, step=0.05,
                            help="Wealthsimple charges 1.5% on CAD↔USD conversions (lower on some premium tiers).")
    nxt = c[1].number_input(f"{yr + 1} TFSA dollar limit (once CRA announces it)", min_value=0.0, step=500.0,
                            value=float(s.limit_overrides.get(yr + 1, TFSA_LIMITS.get(yr + 1, TFSA_LIMITS[max(TFSA_LIMITS)]))))
    c[2].markdown(f"<div class='subtle' style='padding-top:1.8rem'>Built-in limits cover 2009–{max(TFSA_LIMITS)}.</div>",
                  unsafe_allow_html=True)
    if st.form_submit_button("Save", type="primary"):
        db.set_setting("fx_fee", fee / 100)
        lo = dict(s.limit_overrides)
        if nxt != TFSA_LIMITS.get(yr + 1):
            lo[yr + 1] = nxt
        db.set_setting("limit_overrides", {str(k): v for k, v in lo.items()})
        data_changed()
        st.success("Saved.")

st.subheader("Ticker mapping")
st.caption("Wealthsimple symbols are matched to Yahoo Finance tickers automatically (TSX → `.TO`, NEO/CDRs → `.NE`, "
           "TSXV → `.V`, US → no suffix). Fix any wrong match here.")
tmap = db.get_ticker_map()
if tmap:
    df = pd.DataFrame(tmap.values())[["symbol", "yf_ticker", "currency", "manual"]]
    df["manual"] = df["manual"].astype(bool)
    ed = st.data_editor(df, hide_index=True, width="stretch", disabled=["symbol", "manual"],
                        column_config={"currency": st.column_config.SelectboxColumn(options=["CAD", "USD"])},
                        key="tmap")
    c = st.columns([1, 1, 4])
    if c[0].button("Save mapping", type="primary"):
        for _, r in ed.iterrows():
            o = tmap[r["symbol"]]
            if r["yf_ticker"] != o["yf_ticker"] or r["currency"] != o["currency"]:
                db.set_ticker(r["symbol"], r["yf_ticker"].strip().upper(), r["currency"], manual=True)
        refresh_prices()
        st.cache_data.clear()
        data_changed()
        st.rerun()
    if c[1].button("Re-detect all"):
        for sym, o in tmap.items():
            if not o["manual"]:
                db.delete_ticker(sym)
        st.cache_data.clear()
        st.rerun()
else:
    st.info("No tickers resolved yet.")

with st.form("add_map"):
    c = st.columns([1, 1, 1, 1])
    sym = c[0].text_input("Wealthsimple symbol")
    tkr = c[1].text_input("Yahoo ticker", placeholder="e.g. SHOP.TO")
    ccy = c[2].selectbox("Currency", ["CAD", "USD"])
    if c[3].form_submit_button("Add override") and sym and tkr:
        db.set_ticker(sym.strip().upper(), tkr.strip().upper(), ccy, manual=True)
        st.cache_data.clear()
        st.rerun()

st.subheader("Data")
c = st.columns([1, 1, 3])
if c[0].button("Load sample portfolio", icon=":material/science:"):
    load_sample()
    st.success("Sample transactions loaded (duplicates skipped).")
with c[1].popover("Delete all transactions", icon=":material/delete_forever:"):
    st.write("This removes every transaction from the local database. Ideas and settings are kept.")
    if st.button("Yes, delete everything", type="primary"):
        db.delete_all_transactions()
        data_changed()
        st.rerun()

st.caption(f"Yahoo connectivity check: USD/CAD = {market.get_fx_rate()[0]:.4f}")
