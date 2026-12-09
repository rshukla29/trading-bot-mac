"""Order races against a simulated IBKR: fills that land after a cancel,
cancels that confirm late or never, position updates that lag executions.

2026-12-09 (replayed below): ORB-0DTE-HP bought 5 SPY calls at the mid; 2
filled, the 45s wait ran out, the bot cancelled and read "2 filled" two
seconds later — but the order was still PendingCancel and the other 3
filled 9s after the cancel. The bot managed 2, its stop sold 2, and 3
calls sat unmanaged with no stop until they were sold by hand.

FakeIB keeps a clock that only ib.sleep() advances, a script of events
(fills, cancel confirmations) that fire as the clock passes them, and a
position book that each fill updates (optionally after a lag)."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from tradingbot import position_guard as pg
from tradingbot.journal import Journal
from tradingbot.options import live_orb

ET = ZoneInfo("America/New_York")
CON = 777


# ---------------------------------------------------------------- simulated IBKR

class FakeIB:
    """`script(order_no, trade, ib)` is called when an order is placed and
    schedules that order's events with ib.at(seconds_from_now, fn)."""

    def __init__(self, held: int = 0, position_lag: float = 0.0):
        self.t = 0.0
        self.events: list[tuple[float, int, object]] = []
        self.book = {CON: held}
        self.position_lag = position_lag
        self.orders: list[NS] = []
        self.scripts: list = []
        self.cancel_delay = 1.0          # seconds until IBKR confirms a cancel (None: never)

    # -- clock
    def at(self, dt: float, fn) -> None:
        self.events.append((self.t + dt, len(self.events), fn))
        self.events.sort(key=lambda e: (e[0], e[1]))

    def sleep(self, s: float) -> None:
        end = self.t + s
        while self.events and self.events[0][0] <= end:
            when, _, fn = self.events.pop(0)
            self.t = when
            fn()
        self.t = end

    # -- orders
    def placeOrder(self, contract, order):
        trade = NS(contract=contract, order=order,
                   orderStatus=NS(status="Submitted", filled=0, avgFillPrice=0.0))
        self.orders.append(trade)
        script = self.scripts[len(self.orders) - 1] if len(self.orders) <= len(self.scripts) else None
        if script:
            script(trade, self)
        return trade

    def fill(self, trade, n: int, price: float):
        """Schedule-able: n more contracts fill at `price`. A fill can land
        while the order is PendingCancel, but not after it's Cancelled."""
        def go():
            st = trade.orderStatus
            if st.status in ("Cancelled", "Filled"):
                return
            n_ = min(n, int(trade.order.totalQuantity) - st.filled)
            st.avgFillPrice = (st.avgFillPrice * st.filled + price * n_) / (st.filled + n_)
            st.filled += n_
            st.status = "Filled" if st.filled == trade.order.totalQuantity else st.status
            sign = 1 if trade.order.action == "BUY" else -1
            book = lambda: self.book.__setitem__(CON, self.book[CON] + sign * n_)  # noqa: E731
            if self.position_lag:
                self.at(self.position_lag, book)
            else:
                book()
        return go

    def cancelOrder(self, order):
        trade = next(t for t in self.orders if t.order is order)
        if trade.orderStatus.status == "Filled":
            return
        trade.orderStatus.status = "PendingCancel"
        if self.cancel_delay is not None:
            def confirm():
                if trade.orderStatus.status != "Filled":
                    trade.orderStatus.status = "Cancelled"
            self.at(self.cancel_delay, confirm)

    def positions(self):
        return [NS(contract=NS(conId=c), position=q) for c, q in self.book.items() if q]


def fills(*steps):
    """Order script: (seconds_after_placing, contracts, price) fills."""
    def script(trade, ib):
        for dt, n, px in steps:
            ib.at(dt, ib.fill(trade, n, px))
    return script


CONTRACT = NS(conId=CON, localSymbol="SPY   261209C00726000", symbol="SPY",
              lastTradeDateOrContractMonth="20261209", strike=726.0, right="C")


def _order(qty, action="BUY"):
    return NS(totalQuantity=qty, action=action)


# ---------------------------------------------------------------- cancel_and_settle

def test_settle_counts_a_fill_that_lands_after_the_cancel():
    ib = FakeIB()
    ib.cancel_delay = 12.0                         # confirm comes after the late fill
    trade = ib.placeOrder(CONTRACT, _order(5))
    ib.fill(trade, 2, 3.13)()
    ib.at(9.0, ib.fill(trade, 3, 3.13))            # today's 3, 9s after the cancel
    assert pg.cancel_and_settle(ib, trade) == 5
    assert trade.orderStatus.status == "Filled"


def test_settle_when_the_whole_order_fills_instead_of_cancelling():
    ib = FakeIB()
    ib.cancel_delay = 5.0
    trade = ib.placeOrder(CONTRACT, _order(4))
    ib.at(0.5, ib.fill(trade, 4, 1.00))
    assert pg.cancel_and_settle(ib, trade) == 4


def test_settle_with_nothing_filled():
    ib = FakeIB()
    trade = ib.placeOrder(CONTRACT, _order(5))
    assert pg.cancel_and_settle(ib, trade) == 0
    assert trade.orderStatus.status == "Cancelled"


def test_settle_gives_up_after_its_timeout_and_warns(caplog):
    ib = FakeIB()
    ib.cancel_delay = None                         # IBKR never confirms
    trade = ib.placeOrder(CONTRACT, _order(5))
    ib.fill(trade, 2, 3.13)()
    assert pg.cancel_and_settle(ib, trade, timeout=20) == 2
    assert ib.t == pytest.approx(20.0)             # bounded, doesn't hang the bot
    assert "still PendingCancel" in caplog.text


def test_settle_doesnt_cancel_an_order_that_already_filled():
    ib = FakeIB()
    trade = ib.placeOrder(CONTRACT, _order(2))
    ib.fill(trade, 2, 1.0)()
    ib.cancelOrder = lambda o: (_ for _ in ()).throw(AssertionError("cancelled a filled order"))
    assert pg.cancel_and_settle(ib, trade) == 2


# ---------------------------------------------------------------- adopt_late_fills

class _J:
    def __init__(self):
        self.updates = []

    def record_orb_partial_exit(self, pid, contracts, pnl, table="orb_positions"):
        self.updates.append((pid, contracts, pnl, table))


def _pos(contracts=2, opened_s=0.0):
    return {"id": 9, "contract": CONTRACT, "contracts": contracts, "partial_pnl": 0.0, "opened_s": opened_s}


def test_adopts_extra_contracts_after_two_ticks_in_a_row():
    ib, j, pos = FakeIB(held=5), _J(), _pos()
    pg.adopt_late_fills(ib, j, pos, "orb_hp_positions", "HP", now_s=10)
    assert pos["contracts"] == 2 and j.updates == []          # one tick could be a lagging update
    pg.adopt_late_fills(ib, j, pos, "orb_hp_positions", "HP", now_s=15)
    assert pos["contracts"] == 5 and j.updates == [(9, 5, 0.0, "orb_hp_positions")]


def test_a_one_tick_blip_is_not_adopted():
    ib, j, pos = FakeIB(held=5), _J(), _pos()
    pg.adopt_late_fills(ib, j, pos, "t", "HP", now_s=10)
    ib.book[CON] = 2
    pg.adopt_late_fills(ib, j, pos, "t", "HP", now_s=15)
    ib.book[CON] = 5
    pg.adopt_late_fills(ib, j, pos, "t", "HP", now_s=20)
    assert pos["contracts"] == 2 and j.updates == []


def test_never_adopts_after_the_window_so_a_later_manual_trade_is_untouched():
    ib, j, pos = FakeIB(held=7), _J(), _pos(opened_s=0.0)
    for now in (pg.ADOPT_WINDOW_S + 1, pg.ADOPT_WINDOW_S + 6):
        pg.adopt_late_fills(ib, j, pos, "t", "HP", now_s=now)
    assert pos["contracts"] == 2 and j.updates == []


def test_never_adopts_for_a_position_recovered_after_a_restart():
    ib, j = FakeIB(held=7), _J()
    pos = _pos()
    del pos["opened_s"]
    for now in (1, 6):
        pg.adopt_late_fills(ib, j, pos, "t", "HP", now_s=now)
    assert pos["contracts"] == 2


def test_fewer_held_than_tracked_is_left_to_the_exit_clamp():
    ib, j, pos = FakeIB(held=1), _J(), _pos(contracts=3)
    for now in (1, 6):
        pg.adopt_late_fills(ib, j, pos, "t", "HP", now_s=now)
    assert pos["contracts"] == 3 and j.updates == []


# ---------------------------------------------------------------- ORB-0DTE-HP end to end

class _Rules(dict):
    def __init__(self):
        super().__init__(trades=1, maxQty=5)

    def capital(self, equity):
        return equity

    def max_premium(self, capital):
        return None

    def quantity(self, capital, cost):
        return 5

    def stop_fraction(self, entry, mult):
        return 0.20

    def ladder_stop(self, entry, peak, mult):
        return None

    def profit_target(self):
        return None


@pytest.fixture
def hp(monkeypatch, tmp_path):
    import tradingbot.run_orb_hp_bot as bot
    clock = {"t": datetime(2026, 12, 9, 9, 45, 14, tzinfo=ET)}
    quote = {"bid": 3.12, "ask": 3.14}
    monkeypatch.setattr(bot, "_now_et", lambda: clock["t"])
    monkeypatch.setattr(bot.rules, "load", lambda sid: _Rules())
    monkeypatch.setattr(bot, "select_orb_contract", lambda *a, **k: CONTRACT)
    q = lambda ib, c: (quote["bid"], quote["ask"], (quote["bid"] + quote["ask"]) / 2)  # noqa: E731
    monkeypatch.setattr(bot, "get_quote", q)
    monkeypatch.setattr(live_orb, "get_quote", q)
    monkeypatch.setattr(bot, "_quote", q)
    monkeypatch.setattr(bot, "_price", lambda ib, c: (quote["bid"] + quote["ask"]) / 2)
    j = Journal(str(tmp_path / "j.db"))
    state = {"symbol": "SPY", "chain": None, "positions": {"C": None, "P": None}}
    pend = {"right": "C", "sma50": 1.0, "sma200": 1.0}
    return NS(bot=bot, clock=clock, quote=quote, j=j, state=state, pend=pend)


def test_replay_2026_12_09_entry_tracks_all_five(hp):
    """2 fill at 52s, the 45s wait ends, cancel sent, 3 more fill 9s later."""
    ib = FakeIB()
    ib.cancel_delay = 12.0
    ib.scripts = [fills((40.0, 2, 3.13), (54.0, 3, 3.13))]
    pos = hp.bot.enter(ib, hp.j, hp.state, hp.pend, 726.0, 100_000)
    assert pos["contracts"] == 5 and ib.book[CON] == 5


def test_replay_2026_12_09_full_day_never_leaves_contracts_behind(hp):
    """Entry undercounted (cancel never confirmed, so settle times out at
    2), the late 3 land afterwards: the tick adopts them, then the stop
    sells all 5 and IBKR ends flat."""
    ib = FakeIB()
    ib.cancel_delay = None
    ib.scripts = [fills((40.0, 2, 3.13), (90.0, 3, 3.13)),     # 3 land after settle's 20s timeout
                  fills((1.0, 5, 2.49))]                       # the stop's sell fills at once
    pos = hp.bot.enter(ib, hp.j, hp.state, hp.pend, 726.0, 100_000)
    assert pos["contracts"] == 2                               # nothing could know about the 3 yet
    hp.state["positions"]["C"] = pos
    ib.sleep(60)                                               # the late 3 fill
    assert ib.book[CON] == 5
    for minute in (47, 48):                                    # two ticks, inside the 5-min window
        hp.clock["t"] = hp.clock["t"].replace(minute=minute)
        hp.bot.adopt_late_fills(ib, hp.j, pos, hp.bot.TABLE, "ORB-0DTE-HP", hp.clock["t"].timestamp())
    assert pos["contracts"] == 5
    hp.quote.update(bid=2.48, ask=2.50)                        # through the 20% stop
    assert hp.bot.check_exit(ib, hp.j, hp.state, pos) is True
    assert ib.orders[-1].order.totalQuantity == 5
    assert ib.book[CON] == 0                                   # flat: nothing unmanaged


def test_entry_that_never_fills_leaves_nothing(hp):
    ib = FakeIB()
    ib.scripts = [fills()]
    assert hp.bot.enter(ib, hp.j, hp.state, hp.pend, 726.0, 100_000) is None
    assert ib.book[CON] == 0


def test_entry_whose_only_fill_lands_after_the_cancel_is_still_managed(hp):
    """Nothing filled during the wait; all 5 fill during PendingCancel.
    Before the fix this returned None with 5 held and nothing managing them."""
    ib = FakeIB()
    ib.cancel_delay = 6.0
    ib.scripts = [fills((47.0, 5, 3.13))]
    pos = hp.bot.enter(ib, hp.j, hp.state, hp.pend, 726.0, 100_000)
    assert pos is not None and pos["contracts"] == 5


def test_entry_trusts_the_position_book_when_it_is_ahead_of_order_status(hp):
    ib = FakeIB()
    ib.cancel_delay = None
    ib.scripts = [fills((40.0, 2, 3.13))]
    real_settle = hp.bot.cancel_and_settle

    def settle_then_late_book(ib_, trade, **k):
        n = real_settle(ib_, trade, timeout=1)
        ib_.book[CON] += 3                     # IBKR's position shows 3 more than the order status
        return n
    hp.bot.cancel_and_settle = settle_then_late_book
    try:
        pos = hp.bot.enter(ib, hp.j, hp.state, hp.pend, 726.0, 100_000)
    finally:
        hp.bot.cancel_and_settle = real_settle
    assert pos["contracts"] == 5


def test_exit_with_a_late_sell_fill_closes_once_without_overselling(hp):
    ib = FakeIB(held=5)
    ib.cancel_delay = 10.0
    ib.scripts = [fills((30.0, 2, 2.49), (50.0, 3, 2.47))]     # 3 land 5s after the cancel
    pos = {"id": hp.j.open_orb_position("SPY", "2026-12-09T14:45:00+00:00", "20261209", 726.0, "C", CON,
                                        3.13, 5, 1.0, 1.0, table=hp.bot.TABLE),
           "contract": CONTRACT, "right": "C", "entry_premium": 3.13, "contracts": 5,
           "partial_pnl": 0.0, "peak_premium": 3.13}
    assert hp.bot.check_exit(ib, hp.j, hp.state, pos, force_reason="stop_loss") is True
    assert len(ib.orders) == 1 and ib.book[CON] == 0           # one order, flat, never short


def test_exit_partial_then_retry_at_the_bid_sells_exactly_the_rest(hp):
    ib = FakeIB(held=5)
    ib.scripts = [fills((30.0, 3, 2.49)), fills((1.0, 2, 2.40))]
    pos = {"id": hp.j.open_orb_position("SPY", "2026-12-09T14:45:00+00:00", "20261209", 726.0, "C", CON,
                                        3.13, 5, 1.0, 1.0, table=hp.bot.TABLE),
           "contract": CONTRACT, "right": "C", "entry_premium": 3.13, "contracts": 5,
           "partial_pnl": 0.0, "peak_premium": 3.13}
    assert hp.bot.check_exit(ib, hp.j, hp.state, pos, force_reason="stop_loss") is False
    assert pos["contracts"] == 2 and ib.book[CON] == 2
    assert hp.bot.check_exit(ib, hp.j, hp.state, pos, force_reason="stop_loss") is True
    assert [o.order.totalQuantity for o in ib.orders] == [5, 2]
    assert float(ib.orders[1].order.lmtPrice) == 3.12                 # the retry goes at the bid
    assert ib.book[CON] == 0


def test_exit_when_ibkr_shows_fewer_than_tracked_never_goes_short(hp):
    ib = FakeIB(held=3)
    ib.scripts = [fills((1.0, 3, 2.49))]
    pos = {"id": 1, "contract": CONTRACT, "right": "C", "entry_premium": 3.13, "contracts": 5,
           "partial_pnl": 0.0, "peak_premium": 3.13}
    hp.j.open_orb_position("SPY", "2026-12-09T14:45:00+00:00", "20261209", 726.0, "C", CON,
                           3.13, 5, 1.0, 1.0, table=hp.bot.TABLE)
    assert hp.bot.check_exit(ib, hp.j, hp.state, pos, force_reason="stop_loss") is True
    assert ib.orders[0].order.totalQuantity == 3 and ib.book[CON] == 0


def test_tick_runs_the_adoption_before_the_exit(hp, monkeypatch):
    seen = []
    monkeypatch.setattr(hp.bot, "adopt_late_fills", lambda *a: seen.append("adopt"))
    monkeypatch.setattr(hp.bot, "check_exit", lambda *a, **k: seen.append("exit") or False)
    monkeypatch.setattr(hp.bot, "GATE", NS(wants_close=lambda: False, entries_allowed=lambda: True))
    hp.state.update(fetched_boundary=None, pending={"C": None, "P": None})
    hp.state["positions"]["C"] = _pos()
    monkeypatch.setattr(hp.bot, "BAR_FETCH_DELAY", 10**9)      # skip bar fetching
    hp.bot.tick(None, None, hp.j, hp.state)
    assert seen == ["adopt", "exit"]


# ---------------------------------------------------------------- ORB (classic) end to end

def test_orb_tick_adopts_even_while_its_exit_check_is_throttled(monkeypatch):
    import tradingbot.run_orb_bot as orb
    now = datetime(2026, 12, 9, 10, 0, tzinfo=ET)
    monkeypatch.setattr(orb, "_now_et", lambda: now)
    monkeypatch.setattr(orb, "GATE", NS(wants_close=lambda: False, entries_allowed=lambda: True))
    calls = []
    monkeypatch.setattr(orb, "adopt_late_fills", lambda ib, j, pos, table, label, now_s: calls.append(table))
    pos = {**_pos(), "last_check": now.timestamp()}            # exit check not due yet
    monkeypatch.setattr(orb, "check_exit", lambda *a, **k: (_ for _ in ()).throw(AssertionError("throttled")))
    orb.tick_symbol(None, None, None, None, {"symbol": "SPY", "position": pos, "underlying": None})
    assert calls == ["orb_positions"]


def test_orb_entry_order_path_tracks_the_late_fills(monkeypatch):
    """The classic ORB entry uses the same order helpers: replay today's race."""
    ib = FakeIB()
    ib.cancel_delay = 12.0
    ib.scripts = [fills((40.0, 2, 3.13), (54.0, 3, 3.13))]
    monkeypatch.setattr(live_orb, "get_quote", lambda ib_, c: (3.12, 3.14, 3.13))
    trade, _ = live_orb.enter_orb_trade(ib, CONTRACT, 5)
    assert not live_orb.wait_for_fill(ib, trade)               # 45s: only 2 filled
    assert max(pg.cancel_and_settle(ib, trade), int(pg.held_qty(ib, CON))) == 5


# ---------------------------------------------------------------- stock bots: cancel the stop, then sell

def test_trend_join_stop_filling_during_its_cancel_is_not_sold_again():
    """Flatten cancels the protective stop then sells at market. If the stop
    fills while PendingCancel, selling as well would leave the account
    short; the bot must see the stop's fill and not sell."""
    import tradingbot.run_trend_join_bot as tj
    ib = FakeIB(held=100)
    ib.cancel_delay = 4.0
    stop = ib.placeOrder(CONTRACT, _order(100, "SELL"))
    ib.at(3.0, ib.fill(stop, 100, 95.9))                        # fills 3s into the cancel
    state = NS(remaining=100, stop=95.9, entry=100.0, breakeven=False)
    pos = tj.LivePosition(id=1, symbol="XYZ", contract=CONTRACT, state=state, stop_trade=stop)
    closed = []
    j = NS(close_trend_join_position=lambda pid, reason, pnl: closed.append((reason, round(pnl, 2))))
    assert tj.flatten(ib, j, pos, "eod_flatten") is True
    assert len(ib.orders) == 1 and ib.book[CON] == 0            # no second sell, not short
    assert closed == [("stop_loss", -410.0)]
