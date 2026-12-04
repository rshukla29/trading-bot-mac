"""Daily entrypoint for the RSI(2) mean-reversion strategy: connect to
IBKR, evaluate the entry universe, manage existing positions against the
RSI(2) overbought exit, open new positions sized by risk-per-trade with an
attached stop-loss, and log everything.

The entry universe is `settings.rsi2_symbols` (the fixed watchlist) plus,
when `rsi2_scan_top_movers` is enabled, today's top US gainers/losers/
most-active from IBKR's scanner (see ibkr/scanner.py), plus, when
`rsi2_scan_sp500` is enabled, S&P 500 names a yfinance screen flags as
RSI(2) buys (sp500_scanner.screen_rsi2_buys) — the fixed list
alone can miss a real setup on a symbol that just isn't one of those 10
names today. Movers overlapping `settings.symbols` (the MA-crossover
bot's watchlist) are excluded so the two independent stock strategies
never end up fighting over the same position (see config.py). Any
currently-held qualifying stock position is always evaluated for its EXIT
signal even if its symbol drops off a later day's scan.

Two guardrails specific to scanner-discovered movers, added after a real
incident on 2026-09-11 (three same-day BUY orders — CADL, OMDA, PMTS —
all still pending, unfilled, when the weekend arrived, each a scanner
pick with elevated single-day volume):

  - The movers scan is skipped entirely on Fridays (see
    should_scan_movers_today): a Friday entry would sit queued over the
    full weekend before it could even fill, compounding weekend gap risk
    on top of a name the scanner already selected *for* being unusually
    volatile that specific day. The fixed watchlist still trades normally
    on Fridays — only new scanner-sourced entries are skipped, and
    existing positions (from any source) are still managed/exited daily
    regardless of day of week.
  - A volume-spike filter blocks any BUY (from either source) when
    today's volume is an extreme multiple of normal — the signature of a
    news/event-driven move rather than routine technical price action,
    which the RSI(2) edge doesn't reliably transfer to. This is a partial
    mitigation, not a complete fix: checked against the 2026-09-11
    incident, it would have caught PMTS (21.5x normal volume) and CADL
    (3.36x), but not OMDA (only 1.75x — not a volume-spike signature at
    all despite also being an ungrounded, now-stale signal by Monday).

All candidates are evaluated first; exits are handled, then new BUYs in
order of lowest RSI(2) first, so limited position slots go to the most
oversold setups rather than whichever symbol sorts first alphabetically.

Intended to be run once per day (after market data for the day is final)
via a scheduled task. Refuses to trade on a non-paper account unless
LIVE_TRADING=true is explicitly set (see ibkr/client.py).

    python -m tradingbot.run_rsi2_bot
"""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from tradingbot import control, rules
from tradingbot.config import settings
from tradingbot.ibkr.client import IBKRClient
from tradingbot.ibkr.data import fetch_daily_bars
from tradingbot.ibkr.orders import place_bracket_buy, place_market_sell
from tradingbot.ibkr.scanner import fetch_top_movers, merge_scan_universe, should_scan_movers_today
from tradingbot.indicators import rsi, volume_spike_ratio
from tradingbot.journal import Journal
from tradingbot.ownership import resolve_ownership
from tradingbot.protection import cancel_orphan_stops, ensure_stops_by_symbol
from tradingbot.sp500_scanner import screen_rsi2_buys
from tradingbot.stock_close import close_owned
from tradingbot.risk import can_open_new_position
from tradingbot.strategy.rsi2_mean_reversion import RSI2MeanReversionStrategy
from tradingbot.ibkr.num import num

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
STRATEGY = "rsi2"


def main() -> None:
    strategy = RSI2MeanReversionStrategy(
        trend_ma=settings.rsi2_trend_ma,
        rsi_period=settings.rsi2_period,
        buy_threshold=settings.rsi2_buy_threshold,
        sell_threshold=settings.rsi2_sell_threshold,
        fib_lookback=settings.rsi2_fib_lookback or None,
        fib_zone=(settings.rsi2_fib_zone_low, settings.rsi2_fib_zone_high),
    )
    journal = Journal(settings.db_path)

    with IBKRClient(settings) as client:
        equity = client.net_liquidation()
        # Size, stops, max open and daily loss limit: the Rules tab (rules.py).
        r = rules.load("rsi2")
        capital = r.capital(equity)
        daily_hit = rules.daily_limit_hit(r, capital)

        # Only positions this bot opened itself (see ownership.py) — never a
        # manual trade, an MA-crossover position, or a Trend Join leftover.
        # Tracking ownership (rather than "any stock off the MA watchlist")
        # still lets a position opened via a dynamic mover get evaluated
        # for its EXIT on a later day after it drops off the scanner.
        held = {
            p.contract.symbol: p for p in client.positions()
            if num(p.position) != 0 and p.contract.secType == "STK"
        }
        open_order_symbols = {t.contract.symbol for t in client.ib.reqAllOpenOrders()}
        ownership = resolve_ownership(journal, STRATEGY, set(held), open_order_symbols)
        rsi2_positions = {s: held[s] for s in ownership.mine}
        # Every owned position must have a working stop; anything already
        # through its 10% level without one is sold (see protection.py).
        cancel_orphan_stops(client.ib, {s for s, p in held.items() if num(p.position) > 0})
        stop_audit_sold = ensure_stops_by_symbol(client.ib, journal, rsi2_positions, r.stock_stop_pcts(rsi2_positions),
                                                 settings.rsi2_stop_loss_pct, "run_rsi2_bot")
        for symbol in stop_audit_sold:
            rsi2_positions.pop(symbol)
        logger.info("Equity: %.2f | RSI2 open positions: %s", equity, list(rsi2_positions))
        gate = control.Gate(STRATEGY, logger)
        if gate.wants_close():
            close_owned(client.ib, journal, STRATEGY, {s: num(p.position) for s, p in held.items()})
            gate.close_done()
            return
        if gate.stopped() and not rsi2_positions:
            logger.warning("RSI(2) is stopped from the dashboard and has no open position — nothing to do")
            return

        movers: list[str] = []
        scan_today = should_scan_movers_today(datetime.now(ET))
        if (settings.rsi2_scan_top_movers or settings.rsi2_scan_sp500) and not scan_today:
            logger.info("Friday: skipping top-movers and S&P 500 scans for new entries (weekend gap risk) — fixed watchlist only")
        if settings.rsi2_scan_top_movers and scan_today:
            try:
                movers = fetch_top_movers(
                    client.ib, settings.rsi2_scan_rows, settings.rsi2_scan_min_price, settings.rsi2_scan_min_volume,
                )
                logger.info("Top movers scan found %d candidates: %s", len(movers), movers)
            except Exception:
                logger.exception("Top-movers scan failed, continuing with fixed watchlist only")

        if settings.rsi2_scan_sp500 and scan_today:
            try:
                sp500_hits = screen_rsi2_buys(
                    strategy, settings.rsi2_period, set(settings.symbols) | ownership.not_mine,
                    settings.rsi2_sp500_max_candidates,
                )
                logger.info("S&P 500 RSI(2) screen (yfinance) found %d candidates: %s", len(sp500_hits), sp500_hits)
                movers = movers + sp500_hits
            except Exception:
                logger.exception("S&P 500 screen failed, continuing without it")

        entry_universe = merge_scan_universe(settings.rsi2_symbols, movers, settings.symbols)
        # Held by someone else (manual or another strategy): never buy on top of it.
        symbols_to_check = sorted((set(entry_universe) - ownership.not_mine - stop_audit_sold) | set(rsi2_positions))
        skipped = set(entry_universe) & ownership.not_mine
        if skipped:
            logger.info("Held but not opened by this bot (left alone): %s", sorted(skipped))

        evaluated = []  # (symbol, bars, signal): IBKR bars are the authority, not the screen
        for symbol in symbols_to_check:
            try:
                bars = fetch_daily_bars(client.ib, symbol, duration="2 Y")
            except Exception:
                logger.exception("Failed to fetch bars for %s, skipping", symbol)
                continue

            if len(bars) < strategy.min_history:
                logger.warning(
                    "%s: only %d bars, strategy needs %d — skipping",
                    symbol, len(bars), strategy.min_history,
                )
                continue

            signal = strategy.generate_signal(symbol, bars)
            journal.log_signal(signal.symbol, signal.action, signal.price, signal.reason, source="run_rsi2_bot")
            evaluated.append((symbol, bars, signal))

        for symbol, bars, signal in order_for_action(evaluated, set(rsi2_positions), settings.rsi2_period):
            held = symbol in rsi2_positions

            if held and signal.action == "EXIT":
                qty = int(num(rsi2_positions[symbol].position))
                place_market_sell(client.ib, symbol, qty)
                journal.log_order(symbol, "SELL", qty, "MKT", broker="IBKR", status="submitted")
                logger.info("EXIT %s x%d (%s)", symbol, qty, signal.reason)
                continue

            if held:
                continue  # already in a position, no RSI overbought exit today; stop-loss is broker-side

            if signal.action != "BUY":
                continue

            spike_ratio = volume_spike_ratio(bars["volume"], settings.rsi2_volume_spike_window).iloc[-1]
            if pd.notna(spike_ratio) and spike_ratio > settings.rsi2_volume_spike_multiplier:
                logger.info(
                    "%s: BUY blocked, volume %.1fx normal (>%0.1fx threshold) — likely news-driven, not a technical dip",
                    symbol, spike_ratio, settings.rsi2_volume_spike_multiplier,
                )
                continue

            if not gate.entries_allowed():
                logger.info("%s: BUY skipped — RSI(2) is %s from the dashboard", symbol, gate.mode())
                continue

            if daily_hit is not None:
                logger.warning("Daily loss limit ($%.0f) reached, skipping new entries for %s", daily_hit, symbol)
                continue

            if not can_open_new_position(len(rsi2_positions), r["maxOpen"]):
                logger.info("Max positions (%d) reached, skipping %s", r["maxOpen"], symbol)
                continue

            qty = r.stock_quantity(capital, signal.price)
            stop_pct = r.stop_fraction(signal.price)
            if qty <= 0:
                logger.info("Computed position size 0 for %s, skipping", symbol)
                continue

            place_bracket_buy(client.ib, symbol, qty, signal.price, stop_pct)
            journal.claim_stock(symbol, STRATEGY)
            journal.log_order(
                symbol, "BUY", qty, "MKT+STP", broker="IBKR", status="submitted",
                stop_price=round(signal.price * (1 - stop_pct), 2),
            )
            rsi2_positions[symbol] = None  # mark as filled-in-this-run to respect max_positions
            logger.info("BUY %s x%d @ ~%.2f (%s)", symbol, qty, signal.price, signal.reason)


def order_for_action(evaluated: list, held: set[str], rsi_period: int) -> list:
    """Held positions first (exits never wait behind entries), then BUY
    candidates by lowest RSI(2), so the most oversold get the limited
    position slots, then everything else."""
    def key(item):
        symbol, bars, signal = item
        if symbol in held:
            return (0, 0.0)
        if signal.action == "BUY":
            return (1, float(rsi(bars["close"], rsi_period).iloc[-1]))
        return (2, 0.0)
    return sorted(evaluated, key=key)


if __name__ == "__main__":
    main()
