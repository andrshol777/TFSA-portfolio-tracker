from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from tfsa import db
from tfsa.constants import T
from tfsa.importer import parse_csv, parse_number
from tfsa.portfolio import build_portfolio, xirr
from tfsa.room import compute_room

SAMPLES = Path(__file__).resolve().parent.parent / "sample_data"


@pytest.fixture()
def dbfile(tmp_path, monkeypatch):
    p = tmp_path / "t.db"
    monkeypatch.setenv("TFSA_DB_PATH", str(p))
    return p


def df(rows):
    d = pd.DataFrame(rows)
    for c in ["symbol", "name", "quantity", "price", "currency", "fx_rate", "commission"]:
        if c not in d:
            d[c] = None
    d["settle_currency"] = d.get("settle_currency", "CAD")
    d["settle_currency"] = d["settle_currency"].fillna("CAD")
    d["date"] = pd.to_datetime(d["date"])
    d["id"] = range(len(d))
    return d


# ---------------------------------------------------------------- importer

def test_parse_number():
    assert parse_number("$1,234.50") == 1234.5
    assert parse_number("(12.00)") == -12.0
    assert parse_number("") is None


def test_statement_import():
    res = parse_csv((SAMPLES / "wealthsimple_statement_sample.csv").read_bytes())
    assert res.format == "Wealthsimple monthly statement"
    counts = res.type_counts()
    assert counts[T.DEPOSIT] == 3 and counts[T.WITHDRAWAL] == 1
    assert counts[T.BUY] == 9 and counts[T.SELL] == 1
    assert any("LOAN" in s["reason"] for s in res.skipped)
    aapl = next(t for t in res.transactions if t["symbol"] == "AAPL" and t["type"] == T.BUY)
    assert aapl["currency"] == "USD" and aapl["fx_rate"] == pytest.approx(1.365)
    assert aapl["price"] == pytest.approx(188.0)
    assert aapl["amount"] == pytest.approx(-1026.48)
    nrt = next(t for t in res.transactions if t["type"] == T.TAX)
    assert nrt["symbol"] == "AAPL" and nrt["amount"] < 0


def test_activity_import_and_account_filter():
    res = parse_csv((SAMPLES / "activity_export_sample.csv").read_bytes())
    assert res.format == "Wealthsimple activity export"
    assert res.accounts == ["RRSP RR9999", "TFSA HQ1234"]
    tfsa = res.filter_accounts(["TFSA HQ1234"])
    types = [t["type"] for t in tfsa]
    assert types.count(T.DEPOSIT) == 1 and types.count(T.WITHDRAWAL) == 1
    assert types.count(T.BUY) == 2 and T.TAX in types and T.DIVIDEND in types
    msft = next(t for t in tfsa if t["symbol"] == "MSFT")
    assert msft["amount"] == pytest.approx(-571.80) and msft["quantity"] == 1


def test_generic_template():
    res = parse_csv((SAMPLES / "generic_template.csv").read_bytes())
    aapl = next(t for t in res.transactions if t["symbol"] == "AAPL" and t["type"] == T.BUY)
    assert aapl["amount"] == pytest.approx(-5 * 188 * 1.365)
    split = next(t for t in res.transactions if t["type"] == T.SPLIT)
    assert split["quantity"] == 2


# ---------------------------------------------------------------- dedup

def test_reimport_is_deduplicated(dbfile):
    data = (SAMPLES / "wealthsimple_statement_sample.csv").read_bytes()
    first = parse_csv(data).transactions
    new, dup = db.insert_transactions(first)
    assert new == len(first) and dup == 0
    new, dup = db.insert_transactions(parse_csv(data).transactions)
    assert new == 0 and dup == len(first)


def test_identical_rows_in_one_file_are_kept(dbfile):
    csv = ("date,transaction,description,amount,balance,currency\n"
           "2024-01-02,CONT,Contribution,100.00,100,CAD\n"
           "2024-01-02,CONT,Contribution,100.00,200,CAD\n")
    new, _ = db.insert_transactions(parse_csv(csv).transactions)
    assert new == 2
    # an overlapping export containing one of them adds nothing
    overlap = "date,transaction,description,amount,balance,currency\n2024-01-02,CONT,Contribution,100.00,100,CAD\n"
    new, dup = db.insert_transactions(parse_csv(overlap).transactions)
    assert (new, dup) == (0, 1)


# ---------------------------------------------------------------- ACB

def test_average_cost_acb():
    t = df([
        {"date": "2024-01-01", "type": T.DEPOSIT, "amount": 5000},
        {"date": "2024-01-02", "type": T.BUY, "symbol": "XEQT", "quantity": 100, "amount": -2500},
        {"date": "2024-02-01", "type": T.BUY, "symbol": "XEQT", "quantity": 100, "amount": -3000, "commission": 0},
        {"date": "2024-03-01", "type": T.SELL, "symbol": "XEQT", "quantity": 50, "amount": 1600},
    ])
    st = build_portfolio(t)
    p = st.positions["XEQT"]
    assert p.quantity == 150
    assert p.acb_per_share == pytest.approx(27.5)
    assert p.acb == pytest.approx(4125)
    assert p.realized == pytest.approx(1600 - 50 * 27.5)
    assert st.cash["CAD"] == pytest.approx(5000 - 2500 - 3000 + 1600)


def test_fx_fee_on_usd_trades():
    t = df([
        {"date": "2024-01-02", "type": T.BUY, "symbol": "AAPL", "quantity": 10, "currency": "USD",
         "fx_rate": 1.015 * 1.35, "amount": -(10 * 100 * 1.35 * 1.015)},
    ])
    st = build_portfolio(t, fx_fee=0.015)
    p = st.positions["AAPL"]
    assert p.acb == pytest.approx(1370.25)          # fee is inside the ACB
    assert p.fx_fees == pytest.approx(20.25)        # 1.5% of the 1350 mid-market amount


def test_split_keeps_acb():
    t = df([
        {"date": "2024-01-02", "type": T.BUY, "symbol": "NVDA", "quantity": 1, "amount": -1000},
        {"date": "2024-06-10", "type": T.SPLIT, "symbol": "NVDA", "quantity": 10},
    ])
    p = build_portfolio(t).positions["NVDA"]
    assert p.quantity == 10 and p.acb == pytest.approx(1000) and p.acb_per_share == pytest.approx(100)


def test_sample_portfolio_end_state():
    res = parse_csv((SAMPLES / "wealthsimple_statement_sample.csv").read_bytes())
    t = pd.DataFrame(res.transactions)
    t["date"] = pd.to_datetime(t["date"])
    st = build_portfolio(t)
    assert st.positions["XEQT"].quantity == 355
    assert st.positions["NVDA"].quantity == 1
    assert st.cash["CAD"] == pytest.approx(1263.81)
    assert st.net_contributions == pytest.approx(21000)


def test_xirr():
    r = xirr([(date(2024, 1, 1), -1000), (date(2024, 12, 31), 1100)])
    assert r == pytest.approx(0.1, abs=1e-3)


# ---------------------------------------------------------------- room

def test_room_with_withdrawal_addback():
    t = df([
        {"date": "2024-01-15", "type": T.DEPOSIT, "amount": 7000},
        {"date": "2025-01-06", "type": T.DEPOSIT, "amount": 7000},
        {"date": "2025-06-02", "type": T.WITHDRAWAL, "amount": -1000},
        {"date": "2026-01-05", "type": T.DEPOSIT, "amount": 8000},
    ])
    r = compute_room(t, birth_year=2005, as_of=date(2026, 12, 2))
    y = r.years.set_index("Year")
    assert y.loc[2023, "Room on Jan 1"] == 6500
    assert y.loc[2024, "Room on Jan 1"] == 13500
    assert y.loc[2025, "Room remaining"] == 6500           # withdrawal not returned same year
    assert y.loc[2026, "Room on Jan 1"] == 14500           # 6500 + 7000 + 1000 added back
    assert r.room_now == 6500 and r.penalty_total == 0


def test_overcontribution_penalty():
    t = df([
        {"date": "2026-02-10", "type": T.DEPOSIT, "amount": 8000},
        {"date": "2026-05-20", "type": T.WITHDRAWAL, "amount": -1000},
    ])
    r = compute_room(t, birth_year=2008, as_of=date(2026, 12, 2))
    # excess of 1000 during Feb, Mar, Apr, May -> 4 x 1% x 1000
    assert r.penalty_total == pytest.approx(40)
    assert r.room_now == 0
    # the withdrawal only removed an excess, so nothing is added back next year
    assert r.next_year_room == pytest.approx(7000)


def test_cra_anchor():
    t = df([{"date": "2026-03-01", "type": T.DEPOSIT, "amount": 5000},
            {"date": "2020-03-01", "type": T.DEPOSIT, "amount": 99999}])
    r = compute_room(t, birth_year=1990, as_of=date(2026, 12, 2), anchor_year=2026, anchor_room=12000)
    assert r.room_now == 7000 and r.anchored


def test_transfers_ignored_by_default():
    t = df([{"date": "2026-03-01", "type": T.TRANSFER_IN, "amount": 50000}])
    assert compute_room(t, birth_year=2008, as_of=date(2026, 12, 2)).room_now == 7000
    assert compute_room(t, birth_year=2008, as_of=date(2026, 12, 2), count_transfers=True).room_now == -43000


def test_resolve_symbol_prefers_listing_matching_trade_price(dbfile, monkeypatch):
    """Activity exports report unit_price in CAD, so a US stock looks like a CAD trade."""
    from tfsa import market
    quotes = {"AMZN.TO": (29.8, "CAD"), "AMZN": (261.0, "USD"), "XEQT.TO": (44.5, "CAD")}
    monkeypatch.setattr(market, "_probe", lambda t: quotes.get(t))
    # paid 325.66 CAD for 1 AMZN: CDR at ~$30 is far off, the US share (~$372 CAD) is close
    assert market.resolve_symbol("AMZN", "CAD", ref_price_cad=325.66, fx=1.426) == ("AMZN", "USD")
    # a genuine Canadian ETF still resolves to its TSX listing
    assert market.resolve_symbol("XEQT", "CAD", ref_price_cad=43.0, fx=1.426) == ("XEQT.TO", "CAD")


def test_fresh_quotes_skip_the_network(dbfile, monkeypatch):
    from tfsa import market
    db.cache_prices({"XEQT.TO": {"price": 44.5, "prev_close": 44.0, "currency": "CAD"}})
    monkeypatch.setattr(market, "yf", None)  # any network attempt would find no quotes
    q, live = market.get_quotes(["XEQT.TO"])
    assert live and q["XEQT.TO"]["price"] == 44.5 and q["XEQT.TO"]["fetched_at"]
    q, live = market.get_quotes(["XEQT.TO"], force=True)   # forced refresh falls back to the stale copy
    assert not live and q["XEQT.TO"]["stale"]


def test_history_cache_downloads_once(dbfile, monkeypatch):
    from tfsa import market
    calls = []

    def fake(tickers, since):
        calls.append((tuple(tickers), since))
        idx = pd.date_range("2026-01-01", periods=5)
        return pd.DataFrame({t: [1.0, 2.0, 3.0, 4.0, 5.0] for t in tickers}, index=idx)

    monkeypatch.setattr(market, "_download_closes", fake)
    first = market.get_history(["AAA", "BBB"], date(2026, 1, 3))
    second = market.get_history(["AAA", "BBB"], date(2026, 1, 3))
    assert len(calls) == 1 and list(first.columns) == ["AAA", "BBB"]
    assert second.equals(first)


def test_open_tickers_skips_closed_positions():
    from views.common import open_tickers
    t = df([{"date": "2026-01-01", "type": T.BUY, "symbol": "AAA", "quantity": 2, "amount": -10},
            {"date": "2026-02-01", "type": T.SELL, "symbol": "AAA", "quantity": 2, "amount": 12},
            {"date": "2026-01-01", "type": T.BUY, "symbol": "BBB", "quantity": 1, "amount": -5}])
    assert open_tickers(t, {"AAA": "AAA", "BBB": "BBB.TO"}) == ["BBB.TO"]


def test_demo_mode_uses_a_separate_database(monkeypatch, tmp_path):
    monkeypatch.delenv("TFSA_DB_PATH", raising=False)
    monkeypatch.delenv("TFSA_DEMO", raising=False)
    assert db.db_path().name == "tfsa.db" and not db.demo_mode()
    monkeypatch.setenv("TFSA_DEMO", "1")
    assert db.demo_mode() and db.db_path().name == "demo.db"
    monkeypatch.setenv("TFSA_DB_PATH", str(tmp_path / "x.db"))     # an explicit path always wins
    assert db.db_path().name == "x.db"


def test_seed_demo_is_idempotent(dbfile):
    from views.common import seed_demo
    seed_demo()
    n_txn, n_ideas = len(db.load_transactions()), len(db.load_ideas())
    assert n_txn > 20 and n_ideas == 3
    seed_demo()
    assert (len(db.load_transactions()), len(db.load_ideas())) == (n_txn, n_ideas)


def test_reference_prices_cad():
    from tfsa.market import reference_prices_cad
    t = df([
        {"date": "2026-01-01", "type": T.BUY, "symbol": "AMZN", "quantity": 1, "amount": 300.0},
        {"date": "2026-02-01", "type": T.BUY, "symbol": "AMZN", "quantity": 2, "amount": 600.0},
        {"date": "2026-02-01", "type": T.BUY, "symbol": "MSFT", "quantity": 1, "amount": 100.0, "settle_currency": "USD"},
    ])
    refs = reference_prices_cad(t, fx=1.4)
    assert refs["AMZN"] == 300.0
    assert refs["MSFT"] == pytest.approx(140.0)


def test_currency_hint_from_implied_fx():
    from tfsa.market import currency_hints
    res = parse_csv((SAMPLES / "activity_export_sample.csv").read_bytes())
    t = pd.DataFrame(res.filter_accounts(["TFSA HQ1234"]))
    hints = currency_hints(t)
    assert hints["MSFT"] == "USD"      # paid 571.80 CAD for 1 x 410.00 -> converted from USD
    assert hints["XEQT"] == "CAD"      # paid 1000 for 25 x 40.00
