"""Market data through yfinance: ticker resolution, live quotes, USD/CAD, history.

Every network call is wrapped so the app keeps working offline - quotes fall back
to the last cached price in SQLite and are flagged as stale.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import db

log = logging.getLogger(__name__)
FX_TICKER = "CAD=X"  # Yahoo: CAD per 1 USD

try:  # yfinance is optional at import time so tests can run without it
    import yfinance as yf
except ImportError:  # pragma: no cover
    yf = None


def _yahoo_symbol(symbol: str) -> str:
    # Wealthsimple writes class shares with a dot (BRK.B, BBD.B); Yahoo uses a dash.
    return symbol.strip().upper().replace(".", "-")


YAHOO_SUFFIXES = (".TO", ".NE", ".V", ".CN")


def candidates(symbol: str, currency_hint: str | None) -> list[str]:
    raw = symbol.strip().upper()
    if raw.endswith(YAHOO_SUFFIXES) or "=" in raw or raw.startswith("^"):
        return [raw]  # already a Yahoo ticker (e.g. typed in the idea log)
    s = _yahoo_symbol(symbol)
    cad = [f"{s}.TO", f"{s}.NE", f"{s}.V", f"{s}.CN"]
    if currency_hint == "USD":
        return [s] + cad
    if currency_hint == "CAD":
        return cad + [s]
    # unknown: TSX listing first, then the US listing, then NEO/TSXV
    return [cad[0], s] + cad[1:]


def _probe(ticker: str) -> tuple[float, str | None] | None:
    if yf is None:
        return None
    try:
        fi = yf.Ticker(ticker).fast_info
        price = fi.last_price
        ccy = fi.currency
        if price is None or not np.isfinite(price) or price <= 0:
            return None
        return float(price), (ccy or "").upper() or None
    except Exception as e:  # noqa: BLE001 - yfinance raises many types
        log.debug("probe %s failed: %s", ticker, e)
        return None


def resolve_symbol(symbol: str, currency_hint: str | None = None, path=None) -> tuple[str, str | None]:
    """Map a Wealthsimple symbol to a Yahoo ticker (cached in SQLite)."""
    tmap = db.get_ticker_map(path)
    if symbol in tmap:
        return tmap[symbol]["yf_ticker"], tmap[symbol]["currency"]
    for c in candidates(symbol, currency_hint):
        got = _probe(c)
        if got is None:
            continue
        _, ccy = got
        if currency_hint and ccy and ccy != currency_hint:
            continue
        db.set_ticker(symbol, c, ccy, manual=False, path=path)
        return c, ccy
    return _yahoo_symbol(symbol) + (".TO" if currency_hint == "CAD" else ""), currency_hint


def currency_hints(txns: pd.DataFrame) -> dict[str, str | None]:
    """Infer each symbol's trading currency from its trades.

    A trade with an FX rate (or explicit USD currency) means a USD listing; a
    CAD-settled trade without FX means a Canadian listing (incl. CDRs).
    """
    hints: dict[str, str | None] = {}
    if txns is None or txns.empty:
        return hints
    trades = txns[txns["type"].isin(["BUY", "SELL"]) & txns["symbol"].notna()]
    for sym, g in trades.groupby("symbol"):
        ccys = g["currency"].dropna().unique().tolist()
        if "USD" in ccys or g["fx_rate"].notna().any():
            hints[sym] = "USD"
        elif "CAD" in ccys:
            hints[sym] = "CAD"
        else:
            hints[sym] = _implied_currency(g)
    return hints


def _implied_currency(g: pd.DataFrame) -> str | None:
    """Infer the trading currency from cash paid vs. quantity x price.

    A CAD-settled trade whose cash is ~1.2-1.7x the quoted notional was converted
    from USD; a ratio of ~1 means the price was already in the settlement currency.
    """
    ok = g.dropna(subset=["price", "quantity"])
    ok = ok[(ok["price"] > 0) & (ok["quantity"] > 0) & (ok["amount"].abs() > 0)]
    if ok.empty:
        return "USD" if (g["settle_currency"] == "USD").all() else None
    ratio = float((ok["amount"].abs() / (ok["quantity"] * ok["price"])).median())
    settle = ok["settle_currency"].mode().iloc[0]
    if 0.97 <= ratio <= 1.03:
        return settle
    if settle == "CAD" and 1.15 <= ratio <= 1.75:
        return "USD"
    if settle == "USD" and 0.55 <= ratio <= 0.9:
        return "CAD"
    return None


def get_quotes(tickers: list[str], path=None) -> tuple[dict[str, dict], bool]:
    """Latest close (live during market hours) and previous close.

    Returns (quotes, live) where live=False means some values came from cache.
    """
    tickers = sorted({t for t in tickers if t})
    if not tickers:
        return {}, True
    quotes: dict[str, dict] = {}
    if yf is not None:
        try:
            data = yf.download(tickers, period="7d", interval="1d", auto_adjust=False,
                               progress=False, group_by="column", threads=True)
            closes = data["Close"] if isinstance(data.columns, pd.MultiIndex) else data[["Close"]].rename(
                columns={"Close": tickers[0]})
            for t in tickers:
                if t not in closes.columns:
                    continue
                s = closes[t].dropna()
                if s.empty:
                    continue
                quotes[t] = {"price": float(s.iloc[-1]),
                             "prev_close": float(s.iloc[-2]) if len(s) > 1 else None,
                             "as_of": str(s.index[-1].date())}
        except Exception as e:  # noqa: BLE001
            log.warning("quote download failed: %s", e)
    tmap = {v["yf_ticker"]: v.get("currency") for v in db.get_ticker_map(path).values()}
    for t, q in quotes.items():
        q["currency"] = tmap.get(t) or ("CAD" if "." in t or t.endswith("=X") else "USD")
    if quotes:
        db.cache_prices(quotes, path)
    missing = [t for t in tickers if t not in quotes]
    live = not missing
    for t, row in db.cached_prices(missing, path).items():
        quotes[t] = {"price": row["price"], "prev_close": row["prev_close"], "currency": row["currency"],
                     "as_of": row["fetched_at"][:10], "stale": True}
    return quotes, live


def get_fx_rate(path=None) -> tuple[float, bool]:
    q, live = get_quotes([FX_TICKER], path)
    if FX_TICKER in q:
        return q[FX_TICKER]["price"], live
    return 1.37, False


def get_history(tickers: list[str], start: date) -> pd.DataFrame:
    """Daily (unadjusted) closes from `start`, columns = tickers. Empty on failure."""
    tickers = sorted({t for t in tickers if t})
    if not tickers or yf is None:
        return pd.DataFrame()
    try:
        data = yf.download(tickers, start=start - timedelta(days=7), auto_adjust=False,
                           progress=False, group_by="column", threads=True)
    except Exception as e:  # noqa: BLE001
        log.warning("history download failed: %s", e)
        return pd.DataFrame()
    if data is None or data.empty:
        return pd.DataFrame()
    if isinstance(data.columns, pd.MultiIndex):
        closes = data["Close"]
    else:
        closes = data[["Close"]].rename(columns={"Close": tickers[0]})
    closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
    return closes


def historical_fx(on: date) -> float | None:
    """USD->CAD close on (or just before) a date; used for manual entries."""
    h = get_history([FX_TICKER], on - timedelta(days=7))
    if h.empty or FX_TICKER not in h.columns:
        return None
    s = h[FX_TICKER].dropna().loc[: pd.Timestamp(on)]
    return float(s.iloc[-1]) if not s.empty else None
