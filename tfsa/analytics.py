"""Portfolio analytics: time-weighted return, benchmark replication, risk, income, projections, rebalancing.

Everything here is a pure function over DataFrames/Series (no Streamlit, no network), so it is
unit-tested in ``tests/test_analytics.py``. Inputs come from ``portfolio.value_history`` (daily account
value and cumulative net contributions, CAD) and the cached price history.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .constants import T, tfsa_limit

TRADING_DAYS = 252


# --------------------------------------------------------------------------- returns

def daily_flows(hist: pd.DataFrame) -> pd.Series:
    """External cash flow per day (CAD, + = money in), from cumulative net contributions."""
    c = hist["net_contributions"]
    return c.diff().fillna(c.iloc[0] if len(c) else 0.0)


def twr_index(hist: pd.DataFrame) -> pd.Series:
    """Time-weighted return index (starts at 1.0): strips out the effect of deposits and withdrawals.

    A day's return is (value - flow) / previous value - 1, i.e. the flow is treated as arriving at the
    close. Days with no prior value (before the first deposit) carry the index forward unchanged.
    """
    v, f = hist["value"], daily_flows(hist)
    prev = v.shift(1)
    r = ((v - f) / prev - 1).where(prev > 1e-9, 0.0).fillna(0.0)
    return (1 + r).cumprod()


def returns_from_index(idx: pd.Series) -> pd.Series:
    return idx.pct_change().dropna()


def benchmark_value(hist: pd.DataFrame, bench_close: pd.Series) -> pd.Series:
    """What the account would be worth had every deposit/withdrawal gone into the benchmark that day."""
    px = bench_close.reindex(hist.index.union(bench_close.index)).sort_index().ffill().bfill().reindex(hist.index)
    units = (daily_flows(hist) / px).cumsum()
    return (units * px).rename("benchmark")


def drawdown(idx: pd.Series) -> pd.Series:
    """Peak-to-trough decline of an index, as a negative fraction."""
    return idx / idx.cummax() - 1


def monthly_returns(idx: pd.Series) -> pd.DataFrame:
    """Calendar grid of monthly returns (rows = year, columns = 1..12) from a return index."""
    if idx.empty:
        return pd.DataFrame()
    month_end = idx.groupby([idx.index.year, idx.index.month]).last()
    prev = month_end.shift(1)
    prev.iloc[0] = idx.iloc[0]
    r = (month_end / prev - 1)
    grid = r.unstack(level=1)
    return grid.reindex(columns=range(1, 13))


@dataclass
class RiskStats:
    total_return: float
    annualised_return: float | None
    volatility: float | None
    sharpe: float | None
    max_drawdown: float
    best_day: float
    worst_day: float
    beta: float | None
    correlation: float | None
    days: int


def risk_stats(idx: pd.Series, bench_idx: pd.Series | None = None, rf: float = 0.0) -> RiskStats:
    """Headline risk/return statistics from a return index (and optionally a benchmark's)."""
    r = returns_from_index(idx)
    days = len(r)
    total = float(idx.iloc[-1] / idx.iloc[0] - 1) if len(idx) > 1 else 0.0
    vol = float(r.std() * np.sqrt(TRADING_DAYS)) if days > 5 else None
    ann = float((1 + total) ** (TRADING_DAYS / days) - 1) if days >= 30 and total > -1 else None
    sharpe = (ann - rf) / vol if ann is not None and vol else None
    beta = corr = None
    if bench_idx is not None and days > 5:
        b = returns_from_index(bench_idx).reindex(r.index).dropna()
        a = r.reindex(b.index)
        if len(b) > 5 and b.var() > 0:
            beta = float(a.cov(b) / b.var())
            corr = float(a.corr(b))
    return RiskStats(total, ann, vol, sharpe, float(drawdown(idx).min()) if len(idx) else 0.0,
                     float(r.max()) if days else 0.0, float(r.min()) if days else 0.0, beta, corr, days)


def correlation_matrix(closes: pd.DataFrame, min_days: int = 20) -> pd.DataFrame:
    """Correlation of daily price returns between holdings."""
    r = closes.dropna(axis=1, how="all").pct_change().dropna(how="all")
    r = r.loc[:, r.count() >= min_days]
    return r.corr() if r.shape[1] >= 2 else pd.DataFrame()


# --------------------------------------------------------------------------- income

def dividend_income(txns: pd.DataFrame, as_of: date | None = None) -> dict:
    """Dividend/interest income by month and by symbol, plus trailing-12-month and run-rate figures.

    Amounts are net of US withholding tax (TAX rows are matched to the same symbol).
    """
    as_of = pd.Timestamp(as_of or date.today())
    empty = {"monthly": pd.DataFrame(), "by_symbol": pd.DataFrame(), "ttm": 0.0, "run_rate": 0.0, "payers": 0}
    if txns is None or txns.empty:
        return empty
    d = txns[txns["type"].isin([T.DIVIDEND, T.INTEREST, T.TAX])].copy()
    if d.empty:
        return empty
    d["date"] = pd.to_datetime(d["date"])
    d["symbol"] = d["symbol"].fillna("Interest")
    d["income"] = np.where(d["type"] == T.TAX, -d["amount"].abs(), d["amount"])  # withholding always reduces income
    d["month"] = d["date"].dt.to_period("M").dt.to_timestamp()
    monthly = d.pivot_table(index="month", columns="symbol", values="income", aggfunc="sum", fill_value=0.0)
    ttm_mask = d["date"] > as_of - pd.Timedelta(days=365)
    ttm = float(d.loc[ttm_mask, "income"].sum())
    last90 = float(d.loc[d["date"] > as_of - pd.Timedelta(days=90), "income"].sum())
    by_symbol = (d[d["type"] == T.DIVIDEND].groupby("symbol")
                 .agg(income=("income", "sum"), payments=("income", "size"), last=("date", "max")))
    taxes = d[d["type"] == T.TAX].groupby("symbol")["income"].sum()
    by_symbol["income"] = by_symbol["income"].add(taxes, fill_value=0.0).reindex(by_symbol.index)
    ttm_sym = d[ttm_mask & (d["type"].isin([T.DIVIDEND, T.TAX]))].groupby("symbol")["income"].sum()
    by_symbol["ttm"] = ttm_sym.reindex(by_symbol.index).fillna(0.0)
    return {"monthly": monthly, "by_symbol": by_symbol.sort_values("income", ascending=False),
            "ttm": ttm, "run_rate": last90 * 4, "payers": int((by_symbol["income"] > 0).sum())}


# --------------------------------------------------------------------------- projection

def contribution_schedule(months: int, monthly: float, room_now: float, start: date | None = None,
                          respect_room: bool = True, overrides: dict[int, float] | None = None) -> np.ndarray:
    """Planned contribution for each future month, capped by TFSA room that refills every Jan 1."""
    start = start or date.today()
    out = np.zeros(months)
    if not respect_room:
        out[:] = monthly
        return out
    room = max(room_now, 0.0)
    year, month = start.year, start.month
    for m in range(months):
        month += 1
        if month > 12:
            month, year = 1, year + 1
            room += tfsa_limit(year, overrides)       # new room arrives on Jan 1
        out[m] = min(monthly, room)
        room -= out[m]
    return out


def monte_carlo(start_value: float, contributions: np.ndarray, annual_return: float, annual_vol: float,
                n_paths: int = 2000, seed: int = 7) -> pd.DataFrame:
    """Percentile fan of account value per month under geometric Brownian motion.

    ``annual_return`` is the expected arithmetic return; monthly log-returns are normal with the matching
    drift. Contributions are added at each month end. Returns columns p5, p25, p50, p75, p95, plus the raw
    terminal values in ``.attrs['terminal']``.
    """
    months = len(contributions)
    rng = np.random.default_rng(seed)
    mu_m = (annual_return - 0.5 * annual_vol ** 2) / 12
    sd_m = annual_vol / np.sqrt(12)
    z = rng.standard_normal((n_paths, months))
    growth = np.exp(mu_m + sd_m * z)
    values = np.empty((n_paths, months + 1))
    values[:, 0] = start_value
    for m in range(months):
        values[:, m + 1] = values[:, m] * growth[:, m] + contributions[m]
    qs = np.percentile(values, [5, 25, 50, 75, 95], axis=0)
    out = pd.DataFrame(qs.T, columns=["p5", "p25", "p50", "p75", "p95"])
    out["contributed"] = start_value + np.concatenate([[0.0], np.cumsum(contributions)])
    out.attrs["terminal"] = values[:, -1]
    return out


def goal_probability(terminal: np.ndarray, target: float) -> float:
    return float((terminal >= target).mean())


# --------------------------------------------------------------------------- rebalancing

def rebalance_plan(values: dict[str, float], prices: dict[str, float], targets: dict[str, float],
                   new_cash: float = 0.0, allow_sells: bool = False) -> pd.DataFrame:
    """Trades that move the portfolio toward target weights.

    ``targets`` are percentages (normalised if they don't sum to 100). With ``allow_sells=False`` only the
    new cash is spent, on the most underweight holdings first (no selling, so no realized gains or FX fees).
    """
    syms = list(values)
    tw = np.array([max(targets.get(s, 0.0), 0.0) for s in syms], dtype=float)
    tw = tw / tw.sum() if tw.sum() > 0 else np.full(len(syms), 1 / max(len(syms), 1))
    v = np.array([values[s] for s in syms], dtype=float)
    total_after = v.sum() + new_cash
    target_val = tw * total_after
    gap = target_val - v
    if allow_sells:
        trade = gap
    else:
        short = np.clip(gap, 0, None)
        scale = min(1.0, new_cash / short.sum()) if short.sum() > 0 else 0.0
        trade = short * scale
    px = np.array([prices.get(s, np.nan) for s in syms], dtype=float)
    df = pd.DataFrame({
        "symbol": syms,
        "weight_now": v / v.sum() if v.sum() else 0.0,
        "weight_target": tw,
        "drift": (v / v.sum() if v.sum() else 0.0) - tw,
        "trade": trade,
        "shares": np.where(px > 0, trade / px, np.nan),
        "weight_after": (v + trade) / (v.sum() + trade.sum()) if (v.sum() + trade.sum()) else 0.0,
    })
    return df
