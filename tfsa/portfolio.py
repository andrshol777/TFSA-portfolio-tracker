"""Portfolio engine: adjusted cost base (CAD), realized P&L, cash, FX fees, history, XIRR.

ACB follows the Canadian average-cost method:
  * BUY  -> ACB += total CAD paid (price x qty x FX + commission, FX fee included)
  * SELL -> ACB of shares sold = ACB x (qty sold / qty held); the per-share ACB is unchanged
  * SPLIT -> share count multiplied by the ratio, ACB unchanged

Gains inside a TFSA are tax-free, so ACB here is a performance measure, not a tax figure.

When a CAD account trades a USD security, Wealthsimple bakes a 1.5% FX fee into the
rate it applies. The CAD cash actually debited (from the CSV) therefore already
includes the fee, and that is what goes into ACB. The fee itself is broken out as
``fee = gross x f / (1 + f)`` on buys and ``gross x f / (1 - f)`` on sells.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from .constants import DEFAULT_FX_FEE, SAME_DAY_ORDER, T

EPS = 1e-9


@dataclass
class Position:
    symbol: str
    name: str | None = None
    currency: str = "CAD"           # trading currency of the security
    settle_currency: str = "CAD"    # currency the account pays in (last trade)
    quantity: float = 0.0
    acb: float = 0.0                # total adjusted cost base, CAD
    realized: float = 0.0           # realized gain/loss, CAD
    dividends: float = 0.0          # gross dividends, CAD
    withholding: float = 0.0        # foreign tax withheld, CAD (positive number)
    fx_fees: float = 0.0            # estimated FX conversion fees paid, CAD
    first_buy: str | None = None

    @property
    def acb_per_share(self) -> float:
        return self.acb / self.quantity if self.quantity > EPS else 0.0


@dataclass
class PortfolioState:
    positions: dict[str, Position] = field(default_factory=dict)
    cash: dict[str, float] = field(default_factory=dict)   # by currency
    deposits: float = 0.0
    withdrawals: float = 0.0
    transfers_in: float = 0.0
    transfers_out: float = 0.0
    interest: float = 0.0
    fees: float = 0.0
    other: float = 0.0
    fx_fees: float = 0.0
    warnings: list[str] = field(default_factory=list)
    flows: list[tuple[date, float]] = field(default_factory=list)  # external cash flows, CAD (+ = money in)

    @property
    def net_contributions(self) -> float:
        return self.deposits - self.withdrawals + self.transfers_in - self.transfers_out

    @property
    def realized(self) -> float:
        return sum(p.realized for p in self.positions.values())

    @property
    def dividends(self) -> float:
        return sum(p.dividends for p in self.positions.values())

    @property
    def withholding(self) -> float:
        return sum(p.withholding for p in self.positions.values())

    def open_positions(self) -> list[Position]:
        return [p for p in self.positions.values() if p.quantity > 1e-6]


def sort_transactions(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out["_order"] = out["type"].map(SAME_DAY_ORDER).fillna(9)
    sort_cols = ["date", "_order"] + (["id"] if "id" in out.columns else [])
    return out.sort_values(sort_cols, kind="stable").drop(columns="_order")


def _rate_on(fx_hist: pd.Series | None, when, fallback: float) -> float:
    """CAD per USD on or before `when` (falls back to `fallback`)."""
    if fx_hist is None or fx_hist.empty:
        return fallback
    ts = pd.Timestamp(when)
    s = fx_hist.loc[:ts]
    if not s.empty:
        return float(s.iloc[-1])
    return float(fx_hist.iloc[0])


def to_cad(amount: float, currency: str, when, fx_hist: pd.Series | None, fx_now: float) -> float:
    if not currency or currency == "CAD":
        return amount
    if currency == "USD":
        return amount * _rate_on(fx_hist, when, fx_now)
    return amount  # other currencies are not expected in a Wealthsimple TFSA


def _val(x, default=0.0) -> float:
    if x is None:
        return default
    try:
        f = float(x)
    except (TypeError, ValueError):
        return default
    return default if np.isnan(f) else f


def build_portfolio(
    txns: pd.DataFrame,
    security_currency: dict[str, str] | None = None,
    fx_hist: pd.Series | None = None,
    fx_now: float = 1.37,
    fx_fee: float = DEFAULT_FX_FEE,
    count_transfers_as_flows: bool = True,
) -> PortfolioState:
    """Replay transactions chronologically and return the resulting state."""
    st = PortfolioState()
    security_currency = security_currency or {}
    if txns is None or txns.empty:
        return st

    for _, r in sort_transactions(txns).iterrows():
        ttype = r["type"]
        when = pd.Timestamp(r["date"]).date()
        settle = (r.get("settle_currency") or "CAD") or "CAD"
        amount = _val(r.get("amount"))
        amount_cad = to_cad(amount, settle, when, fx_hist, fx_now)
        st.cash[settle] = st.cash.get(settle, 0.0) + amount
        sym = r.get("symbol") or None

        if ttype in (T.BUY, T.SELL, T.SPLIT, T.DIVIDEND, T.TAX) and sym:
            pos = st.positions.get(sym)
            if pos is None:
                pos = Position(symbol=sym)
                st.positions[sym] = pos
            if r.get("name") and not pos.name:
                pos.name = r.get("name")
        else:
            pos = None

        if ttype == T.BUY and pos is not None:
            qty = abs(_val(r.get("quantity")))
            trade_ccy = r.get("currency") or security_currency.get(sym) or settle
            cost = -amount_cad if amount_cad else qty * _val(r.get("price")) * (_val(r.get("fx_rate"), 1.0) or 1.0)
            pos.acb += cost
            pos.quantity += qty
            pos.currency = trade_ccy
            pos.settle_currency = settle
            pos.first_buy = pos.first_buy or str(when)
            if trade_ccy != settle and settle == "CAD":
                gross = max(cost - _val(r.get("commission")), 0.0)
                fee = gross * fx_fee / (1 + fx_fee)
                pos.fx_fees += fee
                st.fx_fees += fee

        elif ttype == T.SELL and pos is not None:
            qty = abs(_val(r.get("quantity")))
            proceeds = amount_cad
            if pos.quantity <= EPS:
                st.warnings.append(f"{when}: sold {qty:g} {sym} with no shares on record - ignored for ACB. "
                                   "Import older history or add the missing buy.")
                continue
            if qty > pos.quantity + 1e-6:
                st.warnings.append(f"{when}: sold {qty:g} {sym} but only {pos.quantity:g} on record - "
                                   "ACB computed on the shares held.")
                proceeds *= pos.quantity / qty
                qty = pos.quantity
            cost_sold = pos.acb * qty / pos.quantity
            pos.realized += proceeds - cost_sold
            pos.acb -= cost_sold
            pos.quantity -= qty
            if pos.quantity < 1e-6:
                pos.quantity, pos.acb = 0.0, 0.0
            trade_ccy = r.get("currency") or security_currency.get(sym) or settle
            if trade_ccy != settle and settle == "CAD":
                gross = proceeds + _val(r.get("commission"))
                fee = gross * fx_fee / (1 - fx_fee)
                pos.fx_fees += fee
                st.fx_fees += fee

        elif ttype == T.SPLIT and pos is not None:
            ratio = _val(r.get("quantity"))
            if ratio > 0:
                pos.quantity *= ratio

        elif ttype == T.DIVIDEND:
            if pos is not None:
                pos.dividends += amount_cad
            else:
                st.other += amount_cad
        elif ttype == T.TAX:
            if pos is not None:
                pos.withholding += -amount_cad
            else:
                st.other += amount_cad
        elif ttype == T.DEPOSIT:
            st.deposits += amount_cad
            st.flows.append((when, amount_cad))
        elif ttype == T.WITHDRAWAL:
            st.withdrawals += -amount_cad
            st.flows.append((when, amount_cad))
        elif ttype == T.TRANSFER_IN:
            st.transfers_in += amount_cad
            if count_transfers_as_flows:
                st.flows.append((when, amount_cad))
        elif ttype == T.TRANSFER_OUT:
            st.transfers_out += -amount_cad
            if count_transfers_as_flows:
                st.flows.append((when, amount_cad))
        elif ttype == T.INTEREST:
            st.interest += amount_cad
        elif ttype == T.FEE:
            st.fees += -amount_cad
        elif ttype in (T.OTHER, T.FX_CONVERSION):
            if ttype == T.OTHER:
                st.other += amount_cad

    for c in list(st.cash):
        if abs(st.cash[c]) < 0.005:
            st.cash[c] = 0.0
    return st


# --------------------------------------------------------------------------- valuation

def holdings_table(state: PortfolioState, quotes: dict[str, dict], tickers: dict[str, str],
                   fx_now: float, fx_fee: float = DEFAULT_FX_FEE) -> pd.DataFrame:
    """One row per open position with market value in CAD.

    quotes: yf_ticker -> {price, prev_close, currency}
    tickers: symbol -> yf_ticker
    """
    rows = []
    for p in state.open_positions():
        q = quotes.get(tickers.get(p.symbol, ""), {})
        price = q.get("price")
        prev = q.get("prev_close")
        ccy = q.get("currency") or p.currency
        rate = fx_now if ccy == "USD" else 1.0
        mv = p.quantity * price * rate if price is not None else np.nan
        day = p.quantity * (price - prev) * rate if (price is not None and prev) else np.nan
        liq = mv * (1 - fx_fee) if (ccy == "USD" and p.settle_currency == "CAD") else mv
        rows.append({
            "Symbol": p.symbol,
            "Name": p.name or "",
            "Currency": ccy,
            "Quantity": p.quantity,
            "ACB / share": p.acb_per_share,
            "ACB (CAD)": p.acb,
            "Price": price,
            "Market value (CAD)": mv,
            "Unrealized (CAD)": mv - p.acb if price is not None else np.nan,
            "Unrealized %": (mv / p.acb - 1) if (price is not None and p.acb > 0) else np.nan,
            "Day change (CAD)": day,
            "Dividends (CAD)": p.dividends,
            "Withholding (CAD)": p.withholding,
            "FX fees (CAD)": p.fx_fees,
            "Liquidation value (CAD)": liq,
            "Ticker": tickers.get(p.symbol, ""),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        total = df["Market value (CAD)"].sum(skipna=True)
        df["Weight"] = df["Market value (CAD)"] / total if total else np.nan
        df = df.sort_values("Market value (CAD)", ascending=False, na_position="last").reset_index(drop=True)
    return df


def cash_cad(state: PortfolioState, fx_now: float) -> float:
    return sum(v * (fx_now if c == "USD" else 1.0) for c, v in state.cash.items())


# --------------------------------------------------------------------------- returns

def xirr(flows: list[tuple[date, float]]) -> float | None:
    """Money-weighted annual return. flows: (date, amount) from the investor's view
    (negative = money put in, positive = money taken out / current value)."""
    flows = [(pd.Timestamp(d), a) for d, a in flows if abs(a) > 1e-9]
    if len(flows) < 2 or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)
    years = np.array([(d - t0).days / 365.0 for d, _ in flows])
    amts = np.array([a for _, a in flows])
    if years.max() < 1 / 365:
        return None

    def npv(r):
        return float(np.sum(amts / (1 + r) ** years))

    lo, hi = -0.9999, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-7:
            break
        if f_lo * f_mid < 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return mid


def money_weighted_return(state: PortfolioState, total_value: float, as_of: date | None = None) -> float | None:
    as_of = as_of or date.today()
    flows = [(d, -a) for d, a in state.flows] + [(as_of, total_value)]
    return xirr(flows)


# --------------------------------------------------------------------------- history

def value_history(txns: pd.DataFrame, closes: pd.DataFrame, tickers: dict[str, str],
                  quote_ccy: dict[str, str], fx_series: pd.Series | None, fx_now: float,
                  end: date | None = None) -> pd.DataFrame:
    """Daily account value (CAD) and cumulative net contributions.

    closes: DataFrame of daily closes indexed by date, columns = yf tickers.
    """
    if txns is None or txns.empty:
        return pd.DataFrame()
    txns = sort_transactions(txns)
    start = pd.Timestamp(txns["date"].min()).normalize()
    end_ts = pd.Timestamp(end or date.today()).normalize()
    idx = pd.date_range(start, end_ts, freq="D")

    fx = (fx_series.reindex(idx.union(fx_series.index)).sort_index().ffill().bfill().reindex(idx)
          if fx_series is not None and not fx_series.empty else pd.Series(fx_now, index=idx))
    fx = fx.fillna(fx_now)

    d = txns.copy()
    d["date"] = pd.to_datetime(d["date"]).dt.normalize()
    d["amount"] = d["amount"].fillna(0.0)

    # cash per currency
    total = pd.Series(0.0, index=idx)
    for ccy, grp in d.groupby(d["settle_currency"].fillna("CAD")):
        cum = grp.groupby("date")["amount"].sum().reindex(idx, fill_value=0.0).cumsum()
        total += cum * (fx if ccy == "USD" else 1.0)

    # positions
    for sym, grp in d[d["symbol"].notna() & d["type"].isin([T.BUY, T.SELL, T.SPLIT])].groupby("symbol"):
        held = 0.0
        events = grp.sort_values("date", kind="stable")
        per_day = {}
        for _, r in events.iterrows():
            q = abs(_val(r["quantity"]))
            if r["type"] == T.BUY:
                held += q
            elif r["type"] == T.SELL:
                held = max(held - q, 0.0)
            elif r["type"] == T.SPLIT and q > 0:
                held *= q
            per_day[r["date"]] = held
        qty = pd.Series(per_day).reindex(idx).ffill().fillna(0.0)
        tkr = tickers.get(sym)
        if not tkr or closes is None or tkr not in closes.columns:
            continue
        # back-fill before the first available close so the curve doesn't dip to cash-only
        px = closes[tkr].reindex(idx.union(closes.index)).sort_index().ffill().bfill().reindex(idx)
        rate = fx if quote_ccy.get(tkr) == "USD" else 1.0
        total += (qty * px * rate).fillna(0.0)

    flows_mask = d["type"].isin([T.DEPOSIT, T.WITHDRAWAL, T.TRANSFER_IN, T.TRANSFER_OUT])
    fl = d[flows_mask].copy()
    if not fl.empty:
        fl["cad"] = [
            to_cad(a, c or "CAD", dt, fx_series, fx_now)
            for a, c, dt in zip(fl["amount"], fl["settle_currency"], fl["date"])
        ]
        contrib = fl.groupby("date")["cad"].sum().reindex(idx, fill_value=0.0).cumsum()
    else:
        contrib = pd.Series(0.0, index=idx)

    out = pd.DataFrame({"value": total, "net_contributions": contrib})
    return out[out.index.dayofweek < 5] if len(out) > 10 else out
