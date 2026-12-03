"""SQLite storage: transactions (hash-deduplicated), ideas, settings, ticker map, price cache."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import pandas as pd

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "tfsa.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    hash            TEXT    NOT NULL UNIQUE,
    date            TEXT    NOT NULL,              -- ISO yyyy-mm-dd (trade date when known)
    type            TEXT    NOT NULL,
    symbol          TEXT,
    name            TEXT,
    quantity        REAL,
    price           REAL,                          -- per share, in the security's trading currency
    currency        TEXT,                          -- trading currency of the security (NULL = infer)
    settle_currency TEXT    NOT NULL DEFAULT 'CAD',-- currency the cash moved in
    amount          REAL    NOT NULL DEFAULT 0,    -- signed cash effect in settle_currency, net of commission
    fx_rate         REAL,                          -- effective CAD per 1 unit of trade currency (cross-currency trades)
    commission      REAL    NOT NULL DEFAULT 0,
    description     TEXT,
    account         TEXT,
    source          TEXT,
    imported_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(date);
CREATE INDEX IF NOT EXISTS ix_txn_symbol ON transactions(symbol);

CREATE TABLE IF NOT EXISTS ideas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol       TEXT NOT NULL,
    title        TEXT,
    thesis       TEXT,
    entry_price  REAL,
    target_price REAL,
    stop_loss    REAL,
    conviction   INTEGER DEFAULT 3,
    status       TEXT    DEFAULT 'Watching',
    tags         TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS ticker_map (
    symbol    TEXT PRIMARY KEY,
    yf_ticker TEXT NOT NULL,
    currency  TEXT,
    manual    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS price_cache (
    yf_ticker  TEXT PRIMARY KEY,
    price      REAL NOT NULL,
    prev_close REAL,
    currency   TEXT,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT,
    format      TEXT,
    imported_at TEXT NOT NULL,
    rows_parsed INTEGER,
    rows_new    INTEGER,
    rows_dup    INTEGER
);
"""

TXN_COLUMNS = [
    "date", "type", "symbol", "name", "quantity", "price", "currency",
    "settle_currency", "amount", "fx_rate", "commission", "description",
    "account", "source",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


DEMO_DB_PATH = DEFAULT_DB_PATH.with_name("demo.db")


def demo_mode() -> bool:
    """TFSA_DEMO=1 runs against a separate, auto-seeded sample database, never your real one."""
    return os.environ.get("TFSA_DEMO", "").strip().lower() in {"1", "true", "yes"}


def db_path() -> Path:
    if "TFSA_DB_PATH" in os.environ:
        return Path(os.environ["TFSA_DB_PATH"])
    return DEMO_DB_PATH if demo_mode() else DEFAULT_DB_PATH


@contextmanager
def connect(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    p = Path(path) if path else db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        con.executescript(SCHEMA)
        yield con
        con.commit()
    finally:
        con.close()


# --------------------------------------------------------------------------- hashing

def _norm(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float):
        return f"{v:.6f}".rstrip("0").rstrip(".")
    return str(v).strip().upper()


def base_key(t: dict) -> str:
    """Content fingerprint of a transaction (independent of import time/file)."""
    parts = [
        t.get("date"), t.get("type"), t.get("symbol"), t.get("quantity"),
        round(float(t.get("amount") or 0), 2), t.get("settle_currency"),
        t.get("account"), " ".join(str(t.get("description") or "").split()),
    ]
    return "|".join(_norm(p) for p in parts)


def assign_hashes(txns: list[dict]) -> list[dict]:
    """Attach a SHA-256 hash to each transaction.

    Identical rows inside one file (e.g. two identical fractional buys on the same
    day) are disambiguated with an occurrence counter, so they are both kept, while
    re-importing the same or an overlapping export maps them to the same hashes and
    they are skipped as duplicates.
    """
    seen: dict[str, int] = {}
    for t in txns:
        k = base_key(t)
        n = seen.get(k, 0)
        seen[k] = n + 1
        t["hash"] = hashlib.sha256(f"{k}#{n}".encode()).hexdigest()
    return txns


# --------------------------------------------------------------------------- transactions

def insert_transactions(txns: Iterable[dict], path=None) -> tuple[int, int]:
    """Insert transactions; returns (inserted, duplicates)."""
    txns = list(txns)
    inserted = 0
    with connect(path) as con:
        for t in txns:
            row = {c: t.get(c) for c in TXN_COLUMNS}
            row["settle_currency"] = row["settle_currency"] or "CAD"
            row["amount"] = float(row["amount"] or 0)
            row["commission"] = float(row["commission"] or 0)
            cur = con.execute(
                f"INSERT OR IGNORE INTO transactions (hash, {', '.join(TXN_COLUMNS)}, imported_at) "
                f"VALUES (?, {', '.join('?' * len(TXN_COLUMNS))}, ?)",
                [t["hash"], *row.values(), _now()],
            )
            inserted += cur.rowcount
    return inserted, len(txns) - inserted


def add_manual_transaction(t: dict, path=None) -> None:
    t = dict(t)
    t.setdefault("source", "manual")
    t["hash"] = hashlib.sha256(f"manual|{base_key(t)}|{_now()}|{os.urandom(4).hex()}".encode()).hexdigest()
    insert_transactions([t], path)


def load_transactions(path=None) -> pd.DataFrame:
    with connect(path) as con:
        df = pd.read_sql_query("SELECT * FROM transactions ORDER BY date, id", con)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def update_transaction_fields(txn_id: int, fields: dict, path=None) -> None:
    allowed = {k: v for k, v in fields.items() if k in TXN_COLUMNS}
    if not allowed:
        return
    sets = ", ".join(f"{k} = ?" for k in allowed)
    with connect(path) as con:
        con.execute(f"UPDATE transactions SET {sets} WHERE id = ?", [*allowed.values(), int(txn_id)])


def delete_transactions(ids: Iterable[int], path=None) -> int:
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    with connect(path) as con:
        cur = con.execute(f"DELETE FROM transactions WHERE id IN ({','.join('?' * len(ids))})", ids)
        return cur.rowcount


def delete_all_transactions(path=None) -> None:
    with connect(path) as con:
        con.execute("DELETE FROM transactions")
        con.execute("DELETE FROM imports")


def log_import(filename: str, fmt: str, parsed: int, new: int, dup: int, path=None) -> None:
    with connect(path) as con:
        con.execute(
            "INSERT INTO imports (filename, format, imported_at, rows_parsed, rows_new, rows_dup) VALUES (?,?,?,?,?,?)",
            (filename, fmt, _now(), parsed, new, dup),
        )


def load_imports(path=None) -> pd.DataFrame:
    with connect(path) as con:
        return pd.read_sql_query("SELECT * FROM imports ORDER BY id DESC", con)


# --------------------------------------------------------------------------- settings

def get_setting(key: str, default=None, path=None):
    with connect(path) as con:
        row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, json.JSONDecodeError):
        return row["value"]


def set_setting(key: str, value, path=None) -> None:
    with connect(path) as con:
        con.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )


# --------------------------------------------------------------------------- ticker map / price cache

def get_ticker_map(path=None) -> dict[str, dict]:
    with connect(path) as con:
        rows = con.execute("SELECT * FROM ticker_map").fetchall()
    return {r["symbol"]: dict(r) for r in rows}


def set_ticker(symbol: str, yf_ticker: str, currency: str | None, manual: bool, path=None) -> None:
    with connect(path) as con:
        con.execute(
            "INSERT INTO ticker_map (symbol, yf_ticker, currency, manual) VALUES (?,?,?,?) "
            "ON CONFLICT(symbol) DO UPDATE SET yf_ticker=excluded.yf_ticker, currency=excluded.currency, manual=excluded.manual",
            (symbol, yf_ticker, currency, int(manual)),
        )


def delete_ticker(symbol: str, path=None) -> None:
    with connect(path) as con:
        con.execute("DELETE FROM ticker_map WHERE symbol = ?", (symbol,))


def cache_prices(quotes: dict[str, dict], path=None) -> None:
    with connect(path) as con:
        for tkr, q in quotes.items():
            con.execute(
                "INSERT INTO price_cache (yf_ticker, price, prev_close, currency, fetched_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(yf_ticker) DO UPDATE SET price=excluded.price, prev_close=excluded.prev_close, "
                "currency=COALESCE(excluded.currency, price_cache.currency), fetched_at=excluded.fetched_at",
                (tkr, q["price"], q.get("prev_close"), q.get("currency"), _now()),
            )


def cached_prices(tickers: Iterable[str], path=None) -> dict[str, dict]:
    tickers = list(tickers)
    if not tickers:
        return {}
    with connect(path) as con:
        rows = con.execute(
            f"SELECT * FROM price_cache WHERE yf_ticker IN ({','.join('?' * len(tickers))})", tickers
        ).fetchall()
    return {r["yf_ticker"]: dict(r) for r in rows}


# --------------------------------------------------------------------------- ideas

IDEA_FIELDS = ["symbol", "title", "thesis", "entry_price", "target_price", "stop_loss",
               "conviction", "status", "tags"]


def load_ideas(path=None) -> pd.DataFrame:
    with connect(path) as con:
        return pd.read_sql_query("SELECT * FROM ideas ORDER BY status, updated_at DESC", con)


def save_idea(idea: dict, idea_id: int | None = None, path=None) -> None:
    data = {k: idea.get(k) for k in IDEA_FIELDS}
    data["symbol"] = (data["symbol"] or "").strip().upper()
    with connect(path) as con:
        if idea_id is None:
            con.execute(
                f"INSERT INTO ideas ({', '.join(IDEA_FIELDS)}, created_at, updated_at) "
                f"VALUES ({', '.join('?' * len(IDEA_FIELDS))}, ?, ?)",
                [*data.values(), _now(), _now()],
            )
        else:
            sets = ", ".join(f"{k} = ?" for k in IDEA_FIELDS)
            con.execute(f"UPDATE ideas SET {sets}, updated_at = ? WHERE id = ?", [*data.values(), _now(), idea_id])


def delete_idea(idea_id: int, path=None) -> None:
    with connect(path) as con:
        con.execute("DELETE FROM ideas WHERE id = ?", (int(idea_id),))
