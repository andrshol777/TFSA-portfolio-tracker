from datetime import date

import pandas as pd
import streamlit as st

from tfsa import db, market
from tfsa.constants import ALL_TYPES, T
from tfsa.importer import parse_csv
from views.common import data_changed, load_settings, money, page_header

page_header("Transactions", "Import Wealthsimple exports, add trades by hand, review and fix categories.")

tab_import, tab_add, tab_all = st.tabs([":material/upload: Import CSV", ":material/add: Add manually",
                                        ":material/list: All transactions"])

# ----------------------------------------------------------------------------- import
with tab_import:
    st.markdown(
        "Upload a **Wealthsimple monthly statement CSV** (`date, transaction, description, amount, balance, currency`), "
        "a **Wealthsimple activity export**, or the **generic template** (see README). "
        "Each row gets a SHA-256 fingerprint, so re-importing an overlapping export only adds what's new."
    )
    files = st.file_uploader("CSV files", type=["csv"], accept_multiple_files=True, label_visibility="collapsed")
    for f in files or []:
        with st.container(border=True):
            try:
                res = parse_csv(f.getvalue())
            except Exception as e:  # noqa: BLE001
                st.error(f"**{f.name}** — {e}")
                continue
            st.markdown(f"**{f.name}** · detected *{res.format}* · {len(res.transactions)} transactions, "
                        f"{len(res.skipped)} skipped")
            chosen = None
            if len(res.accounts) > 1:
                default = [a for a in res.accounts if "TFSA" in a.upper()] or res.accounts
                chosen = st.multiselect("Accounts to import (this export has several)", res.accounts,
                                        default=default, key=f"acct_{f.name}")
            rows = res.filter_accounts(chosen)
            if rows:
                prev = pd.DataFrame(rows)
                counts = prev["type"].value_counts()
                st.caption(" · ".join(f"{k}: {v}" for k, v in counts.items()))
                existing = set(db.load_transactions().get("hash", []))
                prev["status"] = ["duplicate" if h in existing else "new" for h in prev["hash"]]
                n_new = int((prev["status"] == "new").sum())
                st.dataframe(prev[["status", "date", "type", "symbol", "quantity", "price", "currency",
                                   "settle_currency", "amount", "fx_rate", "account", "description"]],
                             hide_index=True, width="stretch", height=260,
                             column_config={"amount": st.column_config.NumberColumn(format="localized"),
                                            "price": st.column_config.NumberColumn(format="%.4f")})
                for w in res.warnings:
                    st.warning(w, icon=":material/help:")
                if res.skipped:
                    with st.expander(f"{len(res.skipped)} skipped row(s)"):
                        st.dataframe(pd.DataFrame(res.skipped), hide_index=True, width="stretch")
                if st.button(f"Import {n_new} new transaction(s)", type="primary", disabled=n_new == 0,
                             key=f"imp_{f.name}"):
                    new, dup = db.insert_transactions(rows)
                    db.log_import(f.name, res.format, len(rows), new, dup)
                    data_changed()
                    st.success(f"Imported {new} new transaction(s); skipped {dup} duplicate(s).")
                    st.rerun()
            else:
                st.info("Nothing to import for the selected account(s).")

    imports = db.load_imports()
    if not imports.empty:
        with st.expander("Import history"):
            st.dataframe(imports, hide_index=True, width="stretch")

# ----------------------------------------------------------------------------- manual
with tab_add:
    s = load_settings()
    with st.form("manual", clear_on_submit=True):
        c = st.columns(4)
        d = c[0].date_input("Date", value=date.today(), max_value=date.today())
        ttype = c[1].selectbox("Type", ALL_TYPES)
        symbol = c[2].text_input("Symbol", placeholder="XEQT, AAPL…").strip().upper()
        settle = c[3].selectbox("Paid from (account currency)", ["CAD", "USD"])
        c = st.columns(4)
        qty = c[0].number_input("Quantity (split: ratio new/old)", min_value=0.0, step=1.0, format="%.4f")
        price = c[1].number_input("Price per share (trading currency)", min_value=0.0, step=0.01, format="%.4f")
        ccy = c[2].selectbox("Trading currency", ["CAD", "USD"])
        commission = c[3].number_input("Commission", min_value=0.0, step=0.01)
        c = st.columns(3)
        fx = c[0].number_input("FX rate CAD per USD (blank = auto)", min_value=0.0, step=0.0001, format="%.4f",
                               help="Effective rate incl. Wealthsimple's fee. Leave 0 to use Yahoo's rate on that "
                                    f"date ± {s.fx_fee * 100:.1f}% fee.")
        amount = c[1].number_input("Cash amount (deposits, dividends, fees… or override for trades)",
                                   min_value=0.0, step=1.0, format="%.2f")
        desc = c[2].text_input("Note")
        ok = st.form_submit_button("Add transaction", type="primary")
    if ok:
        t = dict(date=d.isoformat(), type=ttype, symbol=symbol or None, quantity=qty or None,
                 price=price or None, currency=ccy if ttype in (T.BUY, T.SELL) else None,
                 settle_currency=settle, commission=commission, description=desc or None, fx_rate=None)
        err = None
        if ttype in (T.BUY, T.SELL):
            if not symbol or qty <= 0:
                err = "Trades need a symbol and a quantity."
            elif amount:
                t["amount"] = -amount if ttype == T.BUY else amount
            elif price <= 0:
                err = "Enter a price or the total cash amount."
            else:
                rate = 1.0
                if ccy != settle:
                    if fx:
                        rate = fx
                    else:
                        mid = market.historical_fx(d)
                        if mid is None:
                            err = "Couldn't fetch the historical FX rate — enter it manually."
                        else:
                            rate = mid * (1 + s.fx_fee) if ttype == T.BUY else mid * (1 - s.fx_fee)
                    t["fx_rate"] = rate
                gross = qty * price * rate
                t["amount"] = -(gross + commission) if ttype == T.BUY else gross - commission
        elif ttype == T.SPLIT:
            if not symbol or qty <= 0:
                err = "Splits need a symbol and a ratio (e.g. 4 for a 4-for-1)."
            t["amount"] = 0.0
        else:
            if amount <= 0:
                err = "Enter the cash amount."
            sign = -1 if ttype in (T.WITHDRAWAL, T.TRANSFER_OUT, T.TAX, T.FEE) else 1
            t["amount"] = sign * amount
        if err:
            st.error(err)
        else:
            db.add_manual_transaction(t)
            data_changed()
            st.success(f"Added {ttype} {symbol or ''} · {money(t['amount'], signed=True)} {settle}")

# ----------------------------------------------------------------------------- all
with tab_all:
    tx = db.load_transactions()
    if tx.empty:
        st.info("No transactions yet.")
    else:
        c = st.columns([2, 2, 2, 1])
        types = c[0].multiselect("Type", sorted(tx["type"].unique()))
        syms = c[1].multiselect("Symbol", sorted(tx["symbol"].dropna().unique()))
        dmin, dmax = tx["date"].min().date(), tx["date"].max().date()
        rng = c[2].date_input("Date range", value=(dmin, dmax), min_value=dmin, max_value=dmax)
        view = tx.copy()
        if types:
            view = view[view["type"].isin(types)]
        if syms:
            view = view[view["symbol"].isin(syms)]
        if isinstance(rng, tuple) and len(rng) == 2:
            view = view[(view["date"].dt.date >= rng[0]) & (view["date"].dt.date <= rng[1])]
        c[3].download_button("Export CSV", tx.drop(columns=["hash"]).to_csv(index=False),
                             "tfsa_transactions.csv", "text/csv", width="stretch")

        view = view.sort_values(["date", "id"], ascending=False)
        view.insert(0, "delete", False)
        view["date"] = view["date"].dt.date
        cols = ["delete", "id", "date", "type", "symbol", "quantity", "price", "currency", "settle_currency",
                "amount", "fx_rate", "description", "source"]
        st.caption(f"{len(view)} of {len(tx)} transactions · change a **type** (e.g. OTHER → DEPOSIT) or tick "
                   "**delete**, then save.")
        edited = st.data_editor(
            view[cols], hide_index=True, width="stretch", height=520, key="tx_editor",
            disabled=[c for c in cols if c not in ("delete", "type", "symbol")],
            column_config={
                "delete": st.column_config.CheckboxColumn("🗑", width="small"),
                "type": st.column_config.SelectboxColumn(options=ALL_TYPES, required=True),
                "amount": st.column_config.NumberColumn(format="localized"),
                "price": st.column_config.NumberColumn(format="%.4f"),
                "quantity": st.column_config.NumberColumn(format="%.4f"),
                "fx_rate": st.column_config.NumberColumn(format="%.4f"),
            },
        )
        if st.button("Save changes", type="primary"):
            to_delete = edited.loc[edited["delete"], "id"].tolist()
            orig = view.set_index("id")
            changed = 0
            for _, r in edited[~edited["delete"]].iterrows():
                o = orig.loc[r["id"]]
                fields = {}
                if r["type"] != o["type"]:
                    fields["type"] = r["type"]
                    # keep the cash sign consistent with the new type
                    sign = {T.DEPOSIT: 1, T.WITHDRAWAL: -1, T.TRANSFER_IN: 1, T.TRANSFER_OUT: -1,
                            T.DIVIDEND: 1, T.INTEREST: 1, T.TAX: -1, T.FEE: -1}.get(r["type"])
                    if sign is not None:
                        fields["amount"] = sign * abs(o["amount"])
                if (r["symbol"] or None) != (o["symbol"] or None):
                    fields["symbol"] = (r["symbol"] or "").strip().upper() or None
                if fields:
                    db.update_transaction_fields(int(r["id"]), fields)
                    changed += 1
            n = db.delete_transactions(to_delete)
            data_changed()
            st.success(f"Updated {changed}, deleted {n}.")
            st.rerun()
