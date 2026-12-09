"""No unintended short positions.

2026-09-28: ORB's exit sold 10 contracts at the mid; when the order only
partly filled before its 45s timeout it was cancelled and the next tick
sold all 10 again, ignoring the partial fill. Result: short 11 IWM and 2
SPY same-day puts. The only shorts this account should ever hold are the
iron condor's two sold legs (paired with bought wings).

Three layers, used by every bot:
  1. clamp_sell_qty: a sell never exceeds what IBKR shows as held.
  2. Callers account for partial fills (see run_orb_bot / run_trend_join_bot).
  3. unexpected_shorts: detects any short that isn't a condor leg, so it can
     be bought back (ORB does this every tick for its symbols) and flagged
     in the daily snapshot.
"""
from __future__ import annotations

import logging

from ib_async import IB, MarketOrder

from tradingbot.journal import Journal
from tradingbot.ibkr.num import num

logger = logging.getLogger(__name__)


def held_qty(ib: IB, con_id: int) -> float:
    """Current IBKR position for a contract (0 if none)."""
    return next((num(p.position) for p in ib.positions() if p.contract.conId == con_id), 0.0)


def clamp_sell_qty(wanted: float, held: float) -> int:
    """Largest sell that can't flip a long into a short."""
    return max(0, int(min(wanted, held)))


FINAL_STATUSES = ("Filled", "Cancelled", "ApiCancelled", "Inactive")


def cancel_and_settle(ib: IB, trade, timeout: float = 20.0, poll: float = 0.5) -> int:
    """Cancel an order and wait until IBKR reports it finished before
    reading how much filled. Returns the filled quantity.

    2026-12-09: ORB-0DTE-HP cancelled a 5-lot buy after 2 filled, read the
    fill count 2s later, and managed 2 — but the order was still
    PendingCancel and the other 3 filled 9s after the cancel. Those 3 sat
    unmanaged with no stop. A fixed sleep can't see a fill that loses the
    race with the cancel; only a final status can."""
    if trade.orderStatus.status not in FINAL_STATUSES:
        ib.cancelOrder(trade.order)
    waited = 0.0
    while trade.orderStatus.status not in FINAL_STATUSES and waited < timeout:
        ib.sleep(poll)
        waited += poll
    if trade.orderStatus.status not in FINAL_STATUSES:
        logger.warning("%s: order still %s %.0fs after cancel — fill count may be incomplete",
                       getattr(trade.contract, "localSymbol", "") or trade.contract.symbol,
                       trade.orderStatus.status, timeout)
    return int(num(trade.orderStatus.filled))


ADOPT_WINDOW_S = 300.0   # late fills of the bot's own entry arrive within seconds


def adopt_late_fills(ib: IB, journal: Journal, pos: dict, table: str, label: str, now_s: float) -> None:
    """Second line of defence behind cancel_and_settle: if IBKR holds more
    of the position's contract than the bot tracks, the extra is a late
    fill of the bot's own entry order — take it under management (stop,
    ladder, exits) instead of leaving it unmanaged.

    Only within ADOPT_WINDOW_S of the bot's own entry (`pos["opened_s"]`),
    so a manual trade in the same contract later is never touched, and only
    after two ticks in a row, so a position update that lags an execution
    report isn't mistaken for extra contracts. Entries are skipped when the
    contract is already held, so within the window the contract is the
    bot's alone."""
    opened = pos.get("opened_s")
    if opened is None or now_s - opened > ADOPT_WINDOW_S:
        return
    held = int(held_qty(ib, pos["contract"].conId))
    if held <= pos["contracts"]:
        pos["over_ticks"] = 0
        return
    pos["over_ticks"] = pos.get("over_ticks", 0) + 1
    if pos["over_ticks"] < 2:
        return
    logger.error("%s %s: IBKR holds %d but the bot tracked %d — a late fill of its entry; managing all %d",
                 label, pos["contract"].localSymbol, held, pos["contracts"], held)
    pos["contracts"] = held
    pos["over_ticks"] = 0
    journal.record_orb_partial_exit(pos["id"], held, pos.get("partial_pnl", 0.0), table=table)


def intended_short_conids(journal: Journal) -> set[int]:
    """Contracts that are meant to be short: the sold legs of open iron
    condors and open ORB credit spreads."""
    conids: set[int] = set()
    for row in journal.condor_rows_with_shorts():
        conids.add(row["call_short_conid"])
        conids.add(row["put_short_conid"])
    for row in journal.open_credit_orb_rows():
        conids.add(row["short_conid"])
    return conids


def unexpected_shorts(positions, allowed_conids: set[int]) -> list:
    """Every negative position that isn't an intended condor short leg."""
    return [p for p in positions if num(p.position) < 0 and p.contract.conId not in allowed_conids]


def buy_back(ib: IB, position) -> object:
    """Market BUY to flatten an unintended short."""
    contract = position.contract
    contract.exchange = contract.exchange or "SMART"
    qty = abs(num(position.position))
    logger.error(
        "UNINTENDED SHORT %s x%d — buying back at market",
        contract.localSymbol or contract.symbol, qty,
    )
    return ib.placeOrder(contract, MarketOrder("BUY", qty, tif="DAY"))
