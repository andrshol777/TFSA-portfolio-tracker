"""Wealthsimple CSV import.

Supported inputs (auto-detected from the header row):

1. **Monthly statement CSV** (classic Wealthsimple Trade export)
   ``date, transaction, description, amount, balance, currency``
   e.g. ``AAPL - Apple Inc.: Bought 2.0000 shares (executed at 2024-03-01), FX Rate: 1.3712``

2. **Activity export CSV** (newer Wealthsimple app export)
   ``transaction_date, settlement_date, account_id, account_type, activity_type,
   activity_sub_type, direction, symbol, name, currency, quantity, unit_price,
   commission, net_cash_amount``

3. **Generic template** (anything else, e.g. other brokers or hand-made sheets)
   ``date, type, symbol, quantity, price, currency, settle_currency, amount,
   commission, fx_rate, description``

Every row is mapped to a normalized transaction dict (see ``db.TXN_COLUMNS``).
Rows that cannot be mapped are returned in ``ImportResult.skipped`` with a reason,
so nothing disappears silently.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pandas as pd

from .constants import ALL_TYPES, T
from .db import assign_hashes


@dataclass
class ImportResult:
    format: str
    transactions: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def accounts(self) -> list[str]:
        return sorted({t["account"] for t in self.transactions if t.get("account")})

    def filter_accounts(self, accounts: list[str] | None) -> list[dict]:
        if not accounts:
            return list(self.transactions)
        keep = set(accounts)
        return [t for t in self.transactions if (t.get("account") or "") in keep or not t.get("account")]

    def type_counts(self) -> pd.Series:
        return pd.Series([t["type"] for t in self.transactions], dtype="object").value_counts()


# --------------------------------------------------------------------------- helpers

def _clean_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h).strip().lower()).strip("_")


def parse_number(v) -> float | None:
    """'$1,234.50' -> 1234.5, '(12.00)' -> -12.0, '' -> None."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return None if pd.isna(v) else float(v)
    s = str(v).strip()
    if not s or s.lower() in {"nan", "none", "null", "-", "n/a"}:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[^0-9.\-eE]", "", s)
    if s in {"", "-", "."}:
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return -abs(x) if neg else x


def parse_date(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip()
    if not s:
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    try:
        return pd.to_datetime(s).date().isoformat()
    except (ValueError, TypeError):
        return None


def _str(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v).strip()


def _cur(v, default="CAD") -> str:
    s = _str(v).upper()
    return s if re.fullmatch(r"[A-Z]{3}", s) else default


def _signed(amount: float | None, sign: int) -> float:
    return sign * abs(amount or 0.0)


SIGN = {
    T.BUY: -1, T.SELL: 1, T.DEPOSIT: 1, T.WITHDRAWAL: -1, T.TRANSFER_IN: 1, T.TRANSFER_OUT: -1,
    T.DIVIDEND: 1, T.INTEREST: 1, T.TAX: -1, T.FEE: -1,
}


def _txn(**kw) -> dict:
    base = dict(symbol=None, name=None, quantity=None, price=None, currency=None, settle_currency="CAD",
                amount=0.0, fx_rate=None, commission=0.0, description=None, account=None, source=None)
    base.update(kw)
    if base["symbol"]:
        base["symbol"] = base["symbol"].strip().upper()
    sign = SIGN.get(base["type"])
    if sign is not None:
        base["amount"] = _signed(base["amount"], sign)
    return base


# --------------------------------------------------------------------------- format 1: monthly statement

STATEMENT_CODES = {
    T.DEPOSIT: {"CONT", "DEP", "DEPOSIT", "CONTRIBUTION", "EFT", "E_TRANSFER", "ETRANSFER"},
    T.WITHDRAWAL: {"WD", "WDL", "WITHDRAWAL", "WITHDRAW"},
    T.DIVIDEND: {"DIV", "DIVIDEND", "DIST", "DISTRIBUTION"},
    T.INTEREST: {"INT", "FPLINT", "INTEREST"},
    T.TAX: {"NRT", "WHT", "TAX", "WITHHOLDING"},
    T.FEE: {"FEE", "FEES", "ADMIN"},
    T.TRANSFER_IN: {"TRFIN", "TRF_IN", "TRANSFER_IN", "TRFINTF", "ACATIN"},
    T.TRANSFER_OUT: {"TRFOUT", "TRF_OUT", "TRANSFER_OUT", "ACATOUT"},
    T.FX_CONVERSION: {"FXCONV", "FX", "CONV"},
}
IGNORED_CODES = {"LOAN", "RECALL"}  # stock-lending bookkeeping, no change in ownership or cash

RE_SYMBOL = re.compile(r"^\s*([A-Z0-9][A-Z0-9.\-]*)\s+-\s+(.+?):\s")
RE_TRADE = re.compile(r"\b(Bought|Sold)\s+([\d.,]+)\s+shares?", re.I)
RE_EXEC = re.compile(r"executed at (\d{4}-\d{2}-\d{2})", re.I)
RE_FX = re.compile(r"FX Rate:\s*([\d.]+)", re.I)


def _parse_statement(df: pd.DataFrame, res: ImportResult) -> None:
    for i, r in df.iterrows():
        code = _str(r.get("transaction")).upper()
        desc = _str(r.get("description"))
        date = parse_date(r.get("date"))
        amount = parse_number(r.get("amount"))
        settle = _cur(r.get("currency"))
        raw = r.to_dict()
        if not date:
            res.skipped.append({**raw, "reason": "unreadable date"})
            continue
        if code in IGNORED_CODES:
            res.skipped.append({**raw, "reason": f"{code}: stock-lending record (no cash or ownership change)"})
            continue

        sym_m = RE_SYMBOL.match(desc)
        symbol, name = (sym_m.group(1), sym_m.group(2).strip()) if sym_m else (None, None)
        trade_m = RE_TRADE.search(desc)

        if code in {"BUY", "SELL"} or trade_m:
            if not (trade_m and symbol):
                res.skipped.append({**raw, "reason": "trade row without a parsable symbol/quantity"})
                continue
            ttype = T.BUY if trade_m.group(1).lower() == "bought" else T.SELL
            qty = parse_number(trade_m.group(2)) or 0.0
            exec_m = RE_EXEC.search(desc)
            fx_m = RE_FX.search(desc)
            fx = float(fx_m.group(1)) if fx_m else None
            gross = abs(amount or 0.0)
            trade_ccy = "USD" if fx and settle == "CAD" else settle
            price = (gross / fx / qty) if (fx and qty) else (gross / qty if qty else None)
            res.transactions.append(_txn(
                date=exec_m.group(1) if exec_m else date, type=ttype, symbol=symbol, name=name,
                quantity=qty, price=price, currency=trade_ccy, settle_currency=settle,
                amount=gross, fx_rate=fx, description=desc, source="ws_statement",
            ))
            continue

        ttype = next((t for t, codes in STATEMENT_CODES.items() if code in codes), None)
        if ttype is None:
            if not amount:
                res.skipped.append({**raw, "reason": f"unknown code '{code}' with no cash amount"})
                continue
            ttype = T.OTHER
            res.warnings.append(f"Row {i + 2}: unknown code '{code}' imported as OTHER - review it on the Transactions page.")
        if ttype == T.FX_CONVERSION or ttype == T.OTHER:
            amt = amount or 0.0
        else:
            amt = abs(amount or 0.0)
        res.transactions.append(_txn(
            date=date, type=ttype, symbol=symbol if ttype in {T.DIVIDEND, T.TAX} else None, name=name,
            settle_currency=settle, amount=amt, description=desc, source="ws_statement",
        ))


# --------------------------------------------------------------------------- format 2: activity export

def _classify_activity(at: str, st: str, direction: str, amount: float | None, qty: float | None) -> str | None:
    a = f"{at} {st}".lower().replace("-", "_")
    d = direction.lower()
    positive = (amount or 0) > 0 or d in {"in", "credit", "deposit"}
    if any(k in a for k in ("split", "consolidation")):
        return T.SPLIT
    if "trade" in at.lower() or st.upper() in {"BUY", "SELL", "MARKET_BUY", "LIMIT_BUY", "MARKET_SELL", "LIMIT_SELL"} \
            or "reinvest" in a or "drip" in a:
        if "sell" in a or d == "sell":
            return T.SELL
        if "buy" in a or "reinvest" in a or "drip" in a or d == "buy":
            return T.BUY
        return T.SELL if (amount or 0) > 0 else T.BUY
    if "dividend" in a or "distribution" in a:
        return T.DIVIDEND
    if "withholding" in a or "tax" in a or "nrt" in a:
        return T.TAX
    if "interest" in a or "fplint" in a:
        return T.INTEREST
    if "fee" in a:
        return T.FEE
    if any(k in a for k in ("fx", "exchange", "conversion", "convert")):
        return T.FX_CONVERSION
    if "withdraw" in a:
        return T.WITHDRAWAL
    if any(k in a for k in ("deposit", "contribution", "e_transfer", "etransfer", "eft", "pad", "recurring")):
        return T.DEPOSIT if positive else T.WITHDRAWAL
    if any(k in a for k in ("institutional", "transfer", "acat", "atx")):
        return T.TRANSFER_IN if positive else T.TRANSFER_OUT
    if "moneymovement" in a.replace("_", "") or "money" in a:
        return T.DEPOSIT if positive else T.WITHDRAWAL
    return None


def _parse_activity(df: pd.DataFrame, res: ImportResult) -> None:
    for i, r in df.iterrows():
        raw = r.to_dict()
        date = (parse_date(r.get("effective_date")) or parse_date(r.get("transaction_date"))
                or parse_date(r.get("date")) or parse_date(r.get("settlement_date")))
        if not date:
            res.skipped.append({**raw, "reason": "unreadable date"})
            continue
        at, st, d = _str(r.get("activity_type")), _str(r.get("activity_sub_type")), _str(r.get("direction"))
        amount = parse_number(r.get("net_cash_amount"))
        if amount is None:
            amount = parse_number(r.get("amount"))
        qty = parse_number(r.get("quantity"))
        price = parse_number(r.get("unit_price"))
        commission = abs(parse_number(r.get("commission")) or 0.0)
        ccy = _cur(r.get("currency"))
        symbol = _str(r.get("symbol")) or None
        name = _str(r.get("name")) or None
        acct = " ".join(x for x in (_str(r.get("account_type")), _str(r.get("account_id"))) if x) or None
        ttype = _classify_activity(at, st, d, amount, qty)
        if ttype is None:
            if not amount:
                res.skipped.append({**raw, "reason": f"unrecognized activity '{at}/{st}' with no cash amount"})
                continue
            ttype = T.OTHER
            res.warnings.append(f"Row {i + 2}: activity '{at}/{st}' imported as OTHER - review it on the Transactions page.")
        desc = " / ".join(x for x in (at, st, name) if x)

        if ttype in {T.BUY, T.SELL}:
            if not symbol or not qty:
                res.skipped.append({**raw, "reason": "trade without symbol or quantity"})
                continue
            qty = abs(qty)
            if amount is None and price is not None:
                gross = qty * price
                amount = gross + commission if ttype == T.BUY else gross - commission
            res.transactions.append(_txn(
                date=date, type=ttype, symbol=symbol, name=name, quantity=qty, price=price,
                currency=None, settle_currency=ccy, amount=abs(amount or 0.0), commission=commission,
                description=desc, account=acct, source="ws_activity",
            ))
        elif ttype == T.SPLIT:
            res.skipped.append({**raw, "reason": "stock split - add it manually as a SPLIT with the ratio (new/old)"})
        else:
            amt = (amount or 0.0) if ttype in {T.FX_CONVERSION, T.OTHER} else abs(amount or 0.0)
            res.transactions.append(_txn(
                date=date, type=ttype, symbol=symbol if ttype in {T.DIVIDEND, T.TAX} else None, name=name,
                settle_currency=ccy, amount=amt, commission=commission, description=desc,
                account=acct, source="ws_activity",
            ))


# --------------------------------------------------------------------------- format 3: generic template

TYPE_ALIASES = {
    "CONTRIBUTION": T.DEPOSIT, "CONT": T.DEPOSIT, "WD": T.WITHDRAWAL, "DIV": T.DIVIDEND,
    "INT": T.INTEREST, "NRT": T.TAX, "WITHHOLDING": T.TAX, "TRANSFER IN": T.TRANSFER_IN,
    "TRANSFER OUT": T.TRANSFER_OUT, "FX": T.FX_CONVERSION, "BOUGHT": T.BUY, "SOLD": T.SELL,
}


def _parse_generic(df: pd.DataFrame, res: ImportResult) -> None:
    for i, r in df.iterrows():
        raw = r.to_dict()
        date = parse_date(r.get("date"))
        ttype = _str(r.get("type")).upper().replace("-", "_")
        ttype = TYPE_ALIASES.get(ttype, ttype)
        if not date or ttype not in ALL_TYPES:
            res.skipped.append({**raw, "reason": "missing date or unknown type"})
            continue
        qty = parse_number(r.get("quantity"))
        price = parse_number(r.get("price"))
        amount = parse_number(r.get("amount"))
        commission = abs(parse_number(r.get("commission")) or 0.0)
        fx = parse_number(r.get("fx_rate"))
        ccy = _cur(r.get("currency"), default="") or None
        settle = _cur(r.get("settle_currency"), default=ccy or "CAD")
        if ttype in {T.BUY, T.SELL}:
            if not _str(r.get("symbol")) or not qty:
                res.skipped.append({**raw, "reason": "trade without symbol or quantity"})
                continue
            if amount is None:
                if price is None:
                    res.skipped.append({**raw, "reason": "trade needs either amount or price"})
                    continue
                cross = ccy and ccy != settle
                if cross and not fx:
                    res.skipped.append({**raw, "reason": "cross-currency trade needs amount or fx_rate"})
                    continue
                gross = abs(qty) * price * (fx if cross else 1.0)
                amount = gross + commission if ttype == T.BUY else gross - commission
        res.transactions.append(_txn(
            date=date, type=ttype, symbol=_str(r.get("symbol")) or None, name=_str(r.get("name")) or None,
            quantity=abs(qty) if qty is not None and ttype != T.SPLIT else qty, price=price, currency=ccy,
            settle_currency=settle, amount=amount or 0.0, fx_rate=fx, commission=commission,
            description=_str(r.get("description")) or None, account=_str(r.get("account")) or None,
            source="generic_csv",
        ))


# --------------------------------------------------------------------------- entry point

def detect_format(columns: list[str]) -> str:
    cols = set(columns)
    if {"date", "transaction", "description", "amount"} <= cols:
        return "Wealthsimple monthly statement"
    if "activity_type" in cols and ({"transaction_date", "settlement_date", "date"} & cols):
        return "Wealthsimple activity export"
    if {"date", "type"} <= cols and ({"amount", "quantity"} & cols):
        return "Generic template"
    raise ValueError(
        "Unrecognized CSV layout. Expected a Wealthsimple statement "
        "(date, transaction, description, amount), a Wealthsimple activity export "
        "(transaction_date, activity_type, ...), or the generic template (date, type, ...). "
        f"Found columns: {', '.join(columns)}"
    )


def parse_csv(data: bytes | str | io.IOBase) -> ImportResult:
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig", errors="replace")
    if isinstance(data, str):
        data = io.StringIO(data)
    df = pd.read_csv(data, dtype=str, keep_default_na=False, skip_blank_lines=True)
    df.columns = [_clean_header(c) for c in df.columns]
    df = df.loc[~(df == "").all(axis=1)].reset_index(drop=True)
    fmt = detect_format(list(df.columns))
    res = ImportResult(format=fmt)
    {
        "Wealthsimple monthly statement": _parse_statement,
        "Wealthsimple activity export": _parse_activity,
        "Generic template": _parse_generic,
    }[fmt](df, res)
    assign_hashes(res.transactions)
    return res
