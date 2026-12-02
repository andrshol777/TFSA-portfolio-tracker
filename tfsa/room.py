"""TFSA contribution room under CRA rules.

Room on Jan 1 of year Y =
    unused room carried forward from Y-1
  + the annual dollar limit for Y (only from the year you turn 18 / 2009 onward)
  + withdrawals made in Y-1 (minus any "specified distributions" that only
    removed an excess amount)

During a year contributions use up room; withdrawals do NOT give room back until
next Jan 1. Contributions above available room are an *excess* that is taxed at
1% per month on the highest excess in each month, until it is withdrawn or
absorbed by new room. A withdrawal made while in excess first reduces the excess.

Direct (qualifying) transfers between your own TFSAs do not affect room, so
TRANSFER_IN / TRANSFER_OUT are ignored unless ``count_transfers`` is set.

The calculation only sees the transactions in this app. If you hold other TFSAs,
enter the room CRA shows in My Account on Jan 1 of some year as an anchor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from .constants import (OVERCONTRIBUTION_TAX_RATE, T, TFSA_FIRST_YEAR, TFSA_MIN_AGE,
                        limit_is_estimated, tfsa_limit)


@dataclass
class RoomResult:
    years: pd.DataFrame                 # one row per year
    penalties: pd.DataFrame             # one row per month with an excess
    room_now: float                     # available room today (negative = over-contributed)
    excess_now: float
    next_year_room: float               # estimated room on Jan 1 next year
    contributed_this_year: float
    withdrawn_this_year: float
    start_year: int
    anchored: bool
    notes: list[str] = field(default_factory=list)

    @property
    def penalty_total(self) -> float:
        return float(self.penalties["tax"].sum()) if not self.penalties.empty else 0.0


def eligibility_year(birth_year: int | None) -> int:
    if not birth_year:
        return TFSA_FIRST_YEAR
    return max(TFSA_FIRST_YEAR, int(birth_year) + TFSA_MIN_AGE)


def compute_room(
    txns: pd.DataFrame,
    birth_year: int | None,
    as_of: date | None = None,
    anchor_year: int | None = None,
    anchor_room: float | None = None,
    count_transfers: bool = False,
    limit_overrides: dict[int, float] | None = None,
) -> RoomResult:
    as_of = as_of or date.today()
    cur_year = as_of.year
    notes: list[str] = []

    contrib_types = {T.DEPOSIT} | ({T.TRANSFER_IN} if count_transfers else set())
    withdraw_types = {T.WITHDRAWAL} | ({T.TRANSFER_OUT} if count_transfers else set())

    flows = pd.DataFrame({"date": pd.Series(dtype="datetime64[ns]"),
                          "kind": pd.Series(dtype="object"), "amount": pd.Series(dtype="float64")})
    if txns is not None and not txns.empty:
        d = txns[txns["type"].isin(contrib_types | withdraw_types)].copy()
        if not d.empty:
            d["date"] = pd.to_datetime(d["date"])
            d = d[d["date"].dt.date <= as_of]
            # room is tracked in CAD; USD contributions are rare for TFSAs, treat at face value with a note
            if (d["settle_currency"].fillna("CAD") != "CAD").any():
                notes.append("Some contributions/withdrawals were in USD; CRA measures room in CAD - "
                             "those rows are counted at their face amount. Adjust via the CRA anchor if needed.")
            d["kind"] = d["type"].map(lambda t: "C" if t in contrib_types else "W")
            d["amount"] = d["amount"].abs()
            flows = d[["date", "kind", "amount"]].sort_values("date", kind="stable")

    elig = eligibility_year(birth_year)
    anchored = anchor_year is not None and anchor_room is not None
    start = int(anchor_year) if anchored else elig
    if not flows.empty and not anchored and flows["date"].dt.year.min() < elig:
        notes.append("Some contributions are dated before you became eligible - check your birth year.")

    available = 0.0     # unused room
    excess = 0.0        # over-contribution
    addback = 0.0       # withdrawals to add back next Jan 1
    year_rows, pen_rows = [], []

    for year in range(start, cur_year + 1):
        limit = tfsa_limit(year, limit_overrides) if year >= elig else 0.0
        carried = available
        added_back = addback
        if anchored and year == start:
            available = float(anchor_room)
            limit_shown, carried, added_back = None, None, None
        else:
            available = carried + limit + added_back
            limit_shown = limit
        # new room absorbs an excess carried from last year
        absorbed = min(excess, available)
        excess -= absorbed
        available -= absorbed
        room_jan1 = available - excess

        yf = flows[flows["date"].dt.year == year]
        contributed = float(yf.loc[yf["kind"] == "C", "amount"].sum())
        withdrawn = float(yf.loc[yf["kind"] == "W", "amount"].sum())
        addback = 0.0

        last_month = as_of.month if year == cur_year else 12
        events = list(yf.itertuples(index=False))
        ei = 0
        for month in range(1, last_month + 1):
            peak = excess
            while ei < len(events) and events[ei].date.month == month:
                ev = events[ei]
                if ev.kind == "C":
                    use = min(ev.amount, available)
                    available -= use
                    excess += ev.amount - use
                else:
                    specified = min(ev.amount, excess)   # withdrawal that only removes excess
                    excess -= specified
                    addback += ev.amount - specified
                peak = max(peak, excess)
                ei += 1
            if peak > 0.005:
                pen_rows.append({"month": f"{year}-{month:02d}", "highest_excess": peak,
                                 "tax": round(peak * OVERCONTRIBUTION_TAX_RATE, 2)})

        year_rows.append({
            "Year": year,
            "Annual limit": limit_shown,
            "Limit estimated": limit_is_estimated(year, limit_overrides) if limit_shown is not None else False,
            "Unused room carried in": carried,
            "Withdrawals added back": added_back,
            "Room on Jan 1": room_jan1,
            "Contributions": contributed,
            "Withdrawals": withdrawn,
            "Room remaining": available - excess,
            "Excess at year end": excess,
        })

    years = pd.DataFrame(year_rows)
    next_limit = tfsa_limit(cur_year + 1, limit_overrides) if cur_year + 1 >= elig else 0.0
    nxt_available = available + next_limit + addback
    next_room = nxt_available - excess
    if limit_is_estimated(cur_year + 1, limit_overrides):
        notes.append(f"The {cur_year + 1} dollar limit isn't in the built-in table yet; "
                     f"assumed ${next_limit:,.0f}. Set the official figure in Settings once CRA announces it.")

    this = years.iloc[-1] if not years.empty else None
    return RoomResult(
        years=years,
        penalties=pd.DataFrame(pen_rows, columns=["month", "highest_excess", "tax"]),
        room_now=float(available - excess),
        excess_now=float(excess),
        next_year_room=float(next_room),
        contributed_this_year=float(this["Contributions"]) if this is not None else 0.0,
        withdrawn_this_year=float(this["Withdrawals"]) if this is not None else 0.0,
        start_year=start,
        anchored=anchored,
        notes=notes,
    )
