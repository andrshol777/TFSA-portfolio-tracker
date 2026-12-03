from datetime import date

import numpy as np
import pandas as pd
import pytest

from tfsa import analytics as A
from tfsa.constants import T


def hist(values, contribs, start="2026-01-05"):
    idx = pd.bdate_range(start, periods=len(values))
    return pd.DataFrame({"value": values, "net_contributions": contribs}, index=idx)


def test_twr_ignores_deposits():
    # deposits only, no market movement -> time-weighted return stays flat
    h = hist([100, 100, 200, 200, 200], [100, 100, 200, 200, 200])
    assert A.twr_index(h).iloc[-1] == pytest.approx(1.0)


def test_twr_captures_market_gain_after_deposit():
    h = hist([100, 100, 200, 220, 220], [100, 100, 200, 200, 200])
    assert A.twr_index(h).iloc[-1] == pytest.approx(1.10)


def test_benchmark_replicates_deposits():
    h = hist([100, 100, 200, 200], [100, 100, 200, 200])
    bench = pd.Series([10.0, 10.0, 20.0, 20.0], index=h.index)
    # 100 buys 10 units at $10; 100 more buys 5 units at $20 -> 15 units * $20
    assert A.benchmark_value(h, bench).iloc[-1] == pytest.approx(300.0)


def test_drawdown_and_stats():
    idx = pd.Series([1.0, 1.1, 0.99, 1.05], index=pd.bdate_range("2026-01-05", periods=4))
    assert A.drawdown(idx).min() == pytest.approx(0.99 / 1.1 - 1)
    s = A.risk_stats(idx)
    assert s.max_drawdown == pytest.approx(0.99 / 1.1 - 1)
    assert s.total_return == pytest.approx(0.05)
    assert s.volatility is None and s.beta is None      # too short for annualised figures


def test_beta_of_leveraged_benchmark():
    rng = np.random.default_rng(1)
    b = pd.Series(1 + rng.normal(0, 0.01, 120), index=pd.bdate_range("2026-01-05", periods=120))
    bench_idx = b.cumprod()
    port_idx = (1 + 2 * bench_idx.pct_change().fillna(0)).cumprod()    # exactly 2x the benchmark's daily move
    s = A.risk_stats(port_idx, bench_idx)
    assert s.beta == pytest.approx(2.0, rel=1e-6) and s.correlation == pytest.approx(1.0)


def test_monthly_returns_grid():
    idx = pd.Series([1.0, 1.1, 1.21], index=pd.to_datetime(["2026-01-30", "2026-02-27", "2026-03-31"]))
    g = A.monthly_returns(idx)
    assert g.loc[2026, 2] == pytest.approx(0.10) and g.loc[2026, 3] == pytest.approx(0.10)
    assert list(g.columns) == list(range(1, 13))


def test_contribution_schedule_respects_room_and_refills_in_january():
    c = A.contribution_schedule(6, monthly=500, room_now=900, start=date(2026, 10, 15))
    # Nov 500, Dec 400 (room runs out), Jan +7000 limit refills, then 500 per month
    assert list(c) == [500, 400, 500, 500, 500, 500]
    assert A.contribution_schedule(3, 500, 0, respect_room=False).sum() == 1500


def test_monte_carlo_without_volatility_is_deterministic():
    contrib = np.full(12, 100.0)
    fan = A.monte_carlo(1000, contrib, annual_return=0.12, annual_vol=0.0, n_paths=50)
    assert fan["p5"].iloc[-1] == pytest.approx(fan["p95"].iloc[-1])
    m = (1.12) ** (1 / 12)                                  # drift is exp(r/12) per month with zero vol
    expected = 1000 * np.exp(0.12) + sum(100 * np.exp(0.12 * (11 - k) / 12) for k in range(12))
    assert fan["p50"].iloc[-1] == pytest.approx(expected, rel=1e-6)
    assert fan["contributed"].iloc[-1] == 2200 and m > 1


def test_goal_probability_ordering():
    contrib = np.full(60, 300.0)
    fan = A.monte_carlo(5000, contrib, 0.06, 0.15, n_paths=3000)
    t = fan.attrs["terminal"]
    assert A.goal_probability(t, 1) == 1.0
    assert A.goal_probability(t, 10 ** 9) == 0.0
    assert A.goal_probability(t, 25000) > A.goal_probability(t, 40000)
    assert fan["p5"].iloc[-1] < fan["p50"].iloc[-1] < fan["p95"].iloc[-1]


def test_rebalance_buy_only_funds_the_underweight():
    plan = A.rebalance_plan({"A": 600, "B": 400}, {"A": 10, "B": 20}, {"A": 50, "B": 50}, new_cash=200)
    row = plan.set_index("symbol")
    assert row.loc["A", "trade"] == pytest.approx(0) and row.loc["B", "trade"] == pytest.approx(200)
    assert row.loc["B", "shares"] == pytest.approx(10)
    assert row["weight_after"].round(4).tolist() == [0.5, 0.5]


def test_rebalance_full_can_sell_and_normalises_targets():
    plan = A.rebalance_plan({"A": 800, "B": 200}, {"A": 10, "B": 10}, {"A": 1, "B": 1}, allow_sells=True)
    row = plan.set_index("symbol")
    assert row.loc["A", "trade"] == pytest.approx(-300) and row.loc["B", "trade"] == pytest.approx(300)


def test_rebalance_buy_only_never_sells_or_overspends():
    plan = A.rebalance_plan({"A": 900, "B": 100}, {"A": 1, "B": 1}, {"A": 50, "B": 50}, new_cash=50)
    assert (plan["trade"] >= 0).all() and plan["trade"].sum() == pytest.approx(50)


def test_dividend_income_nets_withholding_and_run_rate():
    rows = [
        {"date": "2026-10-10", "type": T.DIVIDEND, "symbol": "JEPQ", "amount": 2.0},
        {"date": "2026-10-10", "type": T.TAX, "symbol": "JEPQ", "amount": -0.3},
        {"date": "2026-11-10", "type": T.DIVIDEND, "symbol": "VDY", "amount": 4.0},
        {"date": "2025-01-10", "type": T.DIVIDEND, "symbol": "VDY", "amount": 9.0},   # outside trailing 12 months
        {"date": "2026-11-15", "type": T.INTEREST, "symbol": None, "amount": 0.01},
    ]
    d = pd.DataFrame(rows)
    out = A.dividend_income(d, as_of=date(2026, 12, 2))
    assert out["ttm"] == pytest.approx(2.0 - 0.3 + 4.0 + 0.01)
    assert out["run_rate"] == pytest.approx((2.0 - 0.3 + 4.0 + 0.01) * 4)
    assert out["by_symbol"].loc["JEPQ", "income"] == pytest.approx(1.7)
    assert out["by_symbol"].loc["VDY", "income"] == pytest.approx(13.0)
    assert out["payers"] == 2
