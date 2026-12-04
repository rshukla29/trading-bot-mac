"""Numbers from IBKR as plain floats, for ib_async 2.x and 3.x alike.

ib_async 3.0 reports prices, quantities, fills, positions and bars as
Decimal, and "no value" as None (2.x: float, NaN or 0). Decimal and float
don't mix in arithmetic (TypeError), sqlite can't store a Decimal, and None
breaks every comparison. So every number read off an IBKR object goes
through num() before the bots use it, and every number written onto an
existing Order goes through order_value().

    num(trade.orderStatus.avgFillPrice)       # float; 0.0 when IBKR has none
    num(t.bid, nan)                           # float; NaN when missing
    bars_df(ib.reqHistoricalData(...))        # pandas DataFrame of floats
"""
from __future__ import annotations

import math
from decimal import Decimal

import pandas as pd

BAR_FIELDS = ("open", "high", "low", "close", "volume", "average", "barCount")


def num(value, default: float = 0.0) -> float:
    """`value` as a float: Decimal and int converted, None (and a Decimal
    NaN) -> `default`. A float, NaN included, comes back as is."""
    if value is None:
        return default
    if isinstance(value, Decimal):
        return default if value.is_nan() else float(value)
    return float(value)


def bars_df(bars) -> pd.DataFrame:
    """Historical bars as a pandas DataFrame with float columns, like 2.x's
    util.df (3.0's util.df returns polars). Empty DataFrame (never None)
    when there are no bars."""
    rows = []
    for b in bars or []:
        row = {"date": b.date}
        for f in BAR_FIELDS:
            if hasattr(b, f):
                row[f] = num(getattr(b, f), math.nan)
        rows.append(row)
    return pd.DataFrame(rows)


def order_value(x: float):
    """A number to assign onto an Order field (order.auxPrice = ...):
    Decimal under ib_async 3.x, which keeps those fields Decimal; the float
    itself under 2.x."""
    try:
        from ib_async.order import orderDecimal
    except ImportError:          # ib_async 2.x
        return x
    return Decimal(str(x)) if not isinstance(x, Decimal) else x
