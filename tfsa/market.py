"""Market data through yfinance: ticker resolution, live quotes, USD/CAD, history.

Every network call is wrapped so the app keeps working offline - quotes fall back
to the last cached price in SQLite and are flagged as stale.
"""

from __future__ import annotations

import logging
import pickle
from datetime import date, datetime, timedelta, timezone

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


PRICE_MATCH_TOLERANCE = 1.5   # a candidate within this factor of the last trade price is accepted at once
PRICE_MATCH_LIMIT = 3.0       # beyond this factor no candidate is trusted on price alone


def _pick_by_price(symbol: str, currency_hint: str | None, ref_cad: float, fx: float):
    """Choose the listing whose quote is closest to what you actually paid per share (in CAD).

    The CAD hint alone can't tell a Canadian CDR (AMZN.TO at ~$30) from the US share
    converted to CAD (AMZN at ~$370 CAD): the Wealthsimple activity export reports
    ``unit_price`` already converted to CAD, so both look like a CAD trade.
    """
    best = None
    for c in candidates(symbol, currency_hint):
        got = _probe(c)
        if got is None:
            continue
        price, ccy = got
        implied = price * (fx if ccy == "USD" else 1.0)
        miss = max(implied / ref_cad, ref_cad / implied)
        if best is None or miss < best[0]:
            best = (miss, c, ccy)
        if miss <= PRICE_MATCH_TOLERANCE:
            break
    return best if best is not None and best[0] <= PRICE_MATCH_LIMIT else None


def resolve_symbol(symbol: str, currency_hint: str | None = None, path=None,
                   ref_price_cad: float | None = None, fx: float | None = None) -> tuple[str, str | None]:
    """Map a Wealthsimple symbol to a Yahoo ticker (cached in SQLite).

    ``ref_price_cad`` (CAD paid per share on the latest trade) lets the lookup tell a
    US listing from its Canadian CDR when the currency hint is ambiguous.
    """
    tmap = db.get_ticker_map(path)
    if symbol in tmap:
        return tmap[symbol]["yf_ticker"], tmap[symbol]["currency"]
    if ref_price_cad and ref_price_cad > 0 and fx and fx > 0 and not currency_hint == "USD":
        picked = _pick_by_price(symbol, currency_hint, ref_price_cad, fx)
        if picked is not None:
            _, c, ccy = picked
            db.set_ticker(symbol, c, ccy, manual=False, path=path)
            return c, ccy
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


def reference_prices_cad(txns: pd.DataFrame, fx: float) -> dict[str, float]:
    """CAD actually paid/received per share on each symbol's latest trade."""
    out: dict[str, float] = {}
    if txns is None or txns.empty:
        return out
    trades = txns[txns["type"].isin(["BUY", "SELL"]) & txns["symbol"].notna()
                  & (txns["quantity"] > 0) & (txns["amount"].abs() > 0)].sort_values("date")
    for sym, g in trades.groupby("symbol"):
        last = g.iloc[-1]
        per_share = abs(float(last["amount"])) / float(last["quantity"])
        out[sym] = per_share * (fx if last["settle_currency"] == "USD" else 1.0)
    return out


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


QUOTE_MAX_AGE = 300       # seconds a stored quote counts as fresh (survives app restarts)
HISTORY_MAX_AGE = 3600    # seconds before the recent part of the price history is refreshed


def _age_seconds(iso: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def get_quotes(tickers: list[str], path=None, force: bool = False) -> tuple[dict[str, dict], bool]:
    """Latest close (live during market hours) and previous close.

    Returns (quotes, live) where live=False means some values came from cache. Quotes
    fetched less than QUOTE_MAX_AGE seconds ago are served from the local cache without
    touching the network unless ``force`` is set.
    """
    tickers = sorted({t for t in tickers if t})
    if not tickers:
        return {}, True
    if not force:
        stored = db.cached_prices(tickers, path)
        if len(stored) == len(tickers) and all(_age_seconds(r["fetched_at"]) < QUOTE_MAX_AGE for r in stored.values()):
            return {t: {"price": r["price"], "prev_close": r["prev_close"], "currency": r["currency"],
                        "as_of": r["fetched_at"][:10], "fetched_at": r["fetched_at"]} for t, r in stored.items()}, True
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
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for t, q in quotes.items():
        q["currency"] = tmap.get(t) or ("CAD" if "." in t or t.endswith("=X") else "USD")
        q["fetched_at"] = now_iso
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


def _download_closes(tickers: list[str], start: date) -> pd.DataFrame:
    """One yfinance call -> daily unadjusted closes, one column per ticker. Empty on failure."""
    if not tickers or yf is None:
        return pd.DataFrame()
    try:
        data = yf.download(tickers, start=start, auto_adjust=False, progress=False,
                           group_by="column", threads=True)
    except Exception as e:  # noqa: BLE001
        log.warning("history download failed: %s", e)
        return pd.DataFrame()
    if data is None or data.empty:
        return pd.DataFrame()
    if isinstance(data.columns, pd.MultiIndex):
        closes = data["Close"]
    else:
        closes = data[["Close"]].rename(columns={"Close": tickers[0]})
    closes = closes.copy()
    closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
    return closes


def _history_cache_path():
    return db.db_path().with_name("history_cache.pkl")


def _load_history_cache() -> dict:
    try:
        with open(_history_cache_path(), "rb") as f:
            cache = pickle.load(f)
        return cache if isinstance(cache, dict) else {}
    except Exception:  # noqa: BLE001 - missing/corrupt cache just means a refetch
        return {}


def _save_history_cache(cache: dict) -> None:
    try:
        with open(_history_cache_path(), "wb") as f:
            pickle.dump(cache, f)
    except OSError as e:
        log.debug("could not write history cache: %s", e)


def get_history(tickers: list[str], start: date) -> pd.DataFrame:
    """Daily (unadjusted) closes from `start`, columns = tickers. Empty on failure.

    Closes are kept on disk per ticker: tickers not seen before (or needing earlier
    data) are downloaded in full, stale ones only refresh their last ~10 days, and
    fresh ones cost nothing. A restart therefore doesn't re-download the whole history.
    """
    tickers = sorted({t for t in tickers if t})
    if not tickers:
        return pd.DataFrame()
    first = start - timedelta(days=7)
    cache = _load_history_cache()
    full, recent = [], []
    for t in tickers:
        e = cache.get(t)
        if e is None or e["start"] > first:
            full.append(t)
        elif _age_seconds(e["fetched"]) > HISTORY_MAX_AGE:
            recent.append(t)
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    changed = False
    for batch, since in ((full, first), (recent, date.today() - timedelta(days=10))):
        if not batch:
            continue
        new = _download_closes(batch, since)
        for t in batch:
            if t not in new.columns or new[t].dropna().empty:
                continue
            s = new[t].dropna()
            old = cache[t]["closes"] if t in cache else pd.Series(dtype=float)
            merged = pd.concat([old[old.index < s.index.min()], s]) if len(old) else s
            cache[t] = {"closes": merged, "start": min(cache[t]["start"], since) if t in cache else since,
                        "fetched": now_iso}
            changed = True
    if changed:
        _save_history_cache(cache)
    cols = {t: cache[t]["closes"] for t in tickers if t in cache}
    if not cols:
        return pd.DataFrame()
    out = pd.DataFrame(cols)
    return out[out.index >= pd.Timestamp(first)].sort_index()


def historical_fx(on: date) -> float | None:
    """USD->CAD close on (or just before) a date; used for manual entries."""
    h = get_history([FX_TICKER], on - timedelta(days=7))
    if h.empty or FX_TICKER not in h.columns:
        return None
    s = h[FX_TICKER].dropna().loc[: pd.Timestamp(on)]
    return float(s.iloc[-1]) if not s.empty else None
