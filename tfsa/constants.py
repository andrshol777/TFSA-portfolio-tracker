"""Constants: CRA TFSA dollar limits, transaction types, defaults."""

from __future__ import annotations

# CRA annual TFSA dollar limits (canada.ca, "The TFSA dollar limit").
# Years after the last known year fall back to the last known limit unless
# the user sets an override in Settings.
TFSA_LIMITS: dict[int, int] = {
    2009: 5000,
    2010: 5000,
    2011: 5000,
    2012: 5000,
    2013: 5500,
    2014: 5500,
    2015: 10000,
    2016: 5500,
    2017: 5500,
    2018: 5500,
    2019: 6000,
    2020: 6000,
    2021: 6000,
    2022: 6000,
    2023: 6500,
    2024: 7000,
    2025: 7000,
    2026: 7000,
}
TFSA_FIRST_YEAR = 2009
TFSA_MIN_AGE = 18
OVERCONTRIBUTION_TAX_RATE = 0.01  # 1% per month on the highest excess in that month

# Wealthsimple charges a 1.5% FX conversion fee (built into the rate it quotes)
# when a CAD account buys or sells a USD-listed security.
DEFAULT_FX_FEE = 0.015

BASE_CURRENCY = "CAD"


class T:
    """Normalized transaction types."""

    BUY = "BUY"
    SELL = "SELL"
    DEPOSIT = "DEPOSIT"            # contribution (uses TFSA room)
    WITHDRAWAL = "WITHDRAWAL"      # added back to room on Jan 1 of next year
    TRANSFER_IN = "TRANSFER_IN"    # direct transfer from another TFSA (no room impact by default)
    TRANSFER_OUT = "TRANSFER_OUT"  # direct transfer to another TFSA (no room impact by default)
    DIVIDEND = "DIVIDEND"
    INTEREST = "INTEREST"
    TAX = "TAX"                    # foreign withholding tax (e.g. 15% US NRT)
    FEE = "FEE"
    FX_CONVERSION = "FX_CONVERSION"  # cash moved between CAD and USD sub-accounts
    SPLIT = "SPLIT"                # quantity field holds the split ratio (new / old)
    OTHER = "OTHER"


ALL_TYPES = [
    T.BUY, T.SELL, T.DEPOSIT, T.WITHDRAWAL, T.TRANSFER_IN, T.TRANSFER_OUT,
    T.DIVIDEND, T.INTEREST, T.TAX, T.FEE, T.FX_CONVERSION, T.SPLIT, T.OTHER,
]
TRADE_TYPES = {T.BUY, T.SELL}
SECURITY_TYPES = {T.BUY, T.SELL, T.SPLIT, T.DIVIDEND, T.TAX}

# Processing order for transactions on the same day: money in first, then buys,
# then sells, so a same-day deposit -> buy sequence never looks like an overdraft.
SAME_DAY_ORDER = {
    T.DEPOSIT: 0, T.TRANSFER_IN: 1, T.FX_CONVERSION: 2, T.SPLIT: 3, T.BUY: 4,
    T.DIVIDEND: 5, T.INTEREST: 6, T.TAX: 7, T.FEE: 8, T.OTHER: 9, T.SELL: 10,
    T.WITHDRAWAL: 11, T.TRANSFER_OUT: 12,
}


def tfsa_limit(year: int, overrides: dict[int, float] | None = None) -> float:
    """Annual dollar limit for `year` (0 before 2009)."""
    if overrides and year in overrides:
        return float(overrides[year])
    if year < TFSA_FIRST_YEAR:
        return 0.0
    if year in TFSA_LIMITS:
        return float(TFSA_LIMITS[year])
    return float(TFSA_LIMITS[max(TFSA_LIMITS)])


def limit_is_estimated(year: int, overrides: dict[int, float] | None = None) -> bool:
    return not (overrides and year in overrides) and year > max(TFSA_LIMITS)
