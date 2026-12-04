"""IBKR numbers as floats under ib_async 2.x (float/NaN) and 3.x (Decimal/None)."""
import math
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
from ib_async import BarData, LimitOrder, StopOrder

from tradingbot.ibkr.num import bars_df, num, order_value


def test_num_converts_decimal_and_keeps_floats():
    assert num(Decimal("104.9")) == 104.9 and isinstance(num(Decimal("104.9")), float)
    assert num(5) == 5.0 and num(1.25) == 1.25
    assert num(None) == 0.0 and num(None, None) is None
    assert math.isnan(num(None, math.nan)) and math.isnan(num(float("nan")))
    assert num(Decimal("NaN"), -1.0) == -1.0


def test_num_mixes_with_floats():
    """The crash 3.0 brings: Decimal - float raises TypeError."""
    fill, entry = Decimal("5.17"), 1.93
    assert round((num(fill) - entry) * 5 * 100, 2) == 1620.0


def test_bars_df_gives_float_columns():
    bars = [BarData(date=pd.Timestamp("2026-12-04 15:00", tz="UTC"), open=730, high=731.5, low=729.9, close=731.2,
                    volume=1200, average=730.6, barCount=40)]
    for b in bars:  # what ib_async 3 sends
        for f in ("open", "high", "low", "close", "volume", "average"):
            setattr(b, f, Decimal(str(getattr(b, f))))
    df = bars_df(bars)
    assert list(df.columns[:6]) == ["date", "open", "high", "low", "close", "volume"]
    assert df["close"].iloc[-1] == 731.2 and df["close"].dtype == float
    assert (df["close"] * 1.01).iloc[0] > 731   # float arithmetic works


def test_bars_df_empty_and_missing_values():
    assert bars_df([]).empty and bars_df(None).empty
    b = SimpleNamespace(date=pd.Timestamp("2026-12-04"), open=None, high=None, low=None, close=None, volume=None)
    assert math.isnan(bars_df([b])["close"].iloc[0])


def test_order_constructors_and_assignment_take_floats():
    o = StopOrder("SELL", 10, 98.35)
    assert num(o.auxPrice) == 98.35 and num(o.totalQuantity) == 10
    o.auxPrice = order_value(99.1)
    assert num(o.auxPrice) == 99.1
    assert type(o.auxPrice) is type(LimitOrder("BUY", 1, 1.5).lmtPrice)  # same type the library uses
