# trading-bot

> **macOS version.** This repo is the Mac copy of the trading bots, kept
> separate from the Windows version (rshukla29/trading-bot-first): its own
> installer, launchd scheduling, updater and releases. Strategy changes are
> copied over from the Windows repo when wanted; nothing flows back.

Automated trading bots for Interactive Brokers (via `ib_async`): seven
independent strategies covering stocks and SPY options, plus daily,
weekly and monthly P&L reports. **Paper trading only (account `DU…`) until
you explicitly opt into live money.**

**Setting it up for the first time?** Start with the
[setup guide](docs/SETUP.md): what you need and every step, no programming
needed.

## Strategies at a glance

| # | Strategy | Instrument | Style | Schedule (ET, Mon–Fri) | Entrypoint |
|---|---|---|---|---|---|
| 1 | MA-crossover + consolidation retest | Stocks — `WATCHLIST` (19 names) | Trend-following, daily bars, swing (days–weeks) | 4:30pm, right after RSI(2) — `RSI2TradingBot` | `run_ibkr_bot` |
| 2 | RSI(2) mean-reversion | Stocks — `RSI2_WATCHLIST` (10) + S&P 500 yfinance screen (not on Fridays) | Dip-buying, daily bars, swing (days) | 4:30pm — `RSI2TradingBot` | `run_rsi2_bot` |
| 3 | Opening Range Breakout (ORB) | SPY 0DTE calls/puts | Intraday options | 9:30am–4:00pm — `ORBTradingBot` | `run_orb_bot` |
| 4 | Iron condor | SPY options, ~45 DTE | Premium selling, multi-week | 3:45pm — `IronCondorTradingBot` | `run_iron_condor_bot` |
| 5 | Trend Join Long | S&P 500 gap-up stocks | Intraday gap-and-go | 9:50am–4:00pm — `TrendJoinTradingBot` | `run_trend_join_bot` |
| 6 | ORB credit spreads *(paper experiment)* | SPY 0DTE put/call credit spreads | Sells premium on the far side of the range | 10:20am–4:00pm — `CreditOrbTradingBot` | `run_credit_orb_bot` |
| 7 | Stock ORB *(paper experiment)* | S&P 500 stocks | Intraday opening-range breakout ([day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) rules), traded only when its Time Machine agrees | 9:30am–4:00pm — `StockOrbTradingBot` | `run_stock_orb_bot` |
| 8 | ORB-0DTE-HP *(paper experiment)* | SPY 0DTE calls or puts | One trade a day: the first 5-minute candle before 11am in line with the 9 EMA, 50/200 SMA, VWAP and a fresh MACD cross; held to 3:55pm | 9:30am–4:00pm — `OrbHpTradingBot` | `run_orb_hp_bot` |
| — | Step-stop manager (not a strategy) | MA-crossover + RSI(2) positions | Locks profit from +30% (stop +15%, then 15% steps) | 9:25am–4:00pm — `StepStopTradingBot` | `run_step_stop_bot` |

Run any of them manually with `python -m tradingbot.<entrypoint>`.

### Daily schedule (ET, Mon–Fri — macOS launchd)

The times live in one file, [scripts/schedule.json](scripts/schedule.json)
(New York time). `python -m tradingbot.macos register`
([macos.py](src/tradingbot/macos.py)) creates one launchd job per task from
it (the installer runs it), and the Bot controls tab warns if a job's next
run ever drifts from it (see [Scheduling](#4-scheduling)).

| Time | Task | What happens |
|---|---|---|
| 8:00am | `SnapshotPremarketBot` | Premarket report, then rebuilds the dashboard |
| 8:00am → 6:00pm | `BotControlServer` | Control server on `http://127.0.0.1:8765`: rebuilds the dashboard and opens it on the **Bot controls** tab (a tab still open from yesterday reloads itself instead), serves the Start / Pause / Stop buttons, stops itself at 6pm (the browser stays open). Also starts at Windows logon inside those hours |
| 9:25am → 4:00pm | `StepStopTradingBot` | Stop audit, then raises stock stops every ~60s |
| 9:30am → 4:00pm | `ORBTradingBot` | SPY opening-range breakout (filtered), step-up lock; entries 9:45–12:00, flat by 3:55pm |
| 9:30am → 4:00pm | `OrbHpTradingBot` | ORB-0DTE-HP: one call or put a day on the first 5-minute trend-alignment signal 9:35–11:00, held to 3:55pm |
| 9:30am → 4:00pm | `StockOrbTradingBot` | S&P 500 opening-range breakouts; Time Machine check before each entry (trades only if it leans toward the target); entries 9:45–3:30 (max 3), stop/target at IBKR, flat by 3:55pm |
| 9:50am → 4:00pm | `TrendJoinTradingBot` | Gap scans 9:55–12:55, entries 10:05–3:30, flat by 3:51pm |
| 10:20am → 4:00pm | `CreditOrbTradingBot` | 60-min range; entry 10:30–12:00; spread bought back 3:50pm |
| 3:45pm | `IronCondorTradingBot` | Manage / open SPY iron condors |
| 3:57pm | `ExpiryGuardBot` | Safety net: closes any option expiring today still open (normally nothing) |
| 4:15pm | `SP500ScanBot` | Saves the S&P 500 scan (movers, unusual volume, strategy buy signals) to `scans/YYYY/MM/DD/` |
| 4:30pm | `RSI2TradingBot` | RSI(2), then MA-crossover (stop audit first in each) |
| 4:30pm | `SnapshotPostmarketBot` | Postmarket report (+ weekly on Fridays, monthly on the last trading day), then rebuilds the dashboard (an open tab reloads itself) |
| 4:50pm | `DailyReviewBot` | Daily review: facts script + Claude Code (read-only) writes recommendations to `analysis/daily/YYYY/MM/DD/` |

### Strategy workflow

Every strategy follows the same path: **scan → entry rule → checks (any
fails → no trade) → order → exits (first one hit)**. GitHub draws these
charts; the details for each are in the numbered sections below.

```mermaid
flowchart LR
  subgraph PRE["Before the open"]
    P1["8:00 premarket snapshot · control server opens the dashboard"] --> P2["9:25 step-stop manager starts"]
  end
  subgraph DAY["Market hours"]
    D1["9:30 ORB options · Stock ORB"] --> D2["9:50 Trend Join"] --> D3["10:20 Credit ORB"] --> D4["3:45 iron condor"] --> D5["3:50–3:55 intraday bots flat"] --> D6["3:57 expiry guard"]
  end
  subgraph POST["After the close"]
    A1["4:15 S&P 500 scan"] --> A2["4:30 RSI(2) then MA-crossover · postmarket snapshot"] --> A3["4:50 daily review"] --> A4["6:00 control server stops"]
  end
  PRE --> DAY --> POST
```

```mermaid
flowchart LR
  subgraph S1["1 · MA-crossover — 4:30pm, daily bars"]
    direction LR
    a1["WATCHLIST, 19 stocks"] --> a2{"Golden cross 20/50 SMA + trend filters<br/>or consolidation retest"} --> a3{"Max 5 positions · not held<br/>1% risk, ≤ $2,000"} --> a4["Buy at next open<br/>+ GTC stop −10%"] --> a5["Exit: death cross · RSI(14) back below 80<br/>· step stop"]
  end
  subgraph S2["2 · RSI(2) — 4:30pm, daily bars"]
    direction LR
    b1["RSI2 watchlist<br/>+ S&P 500 screen (not Fridays)"] --> b2{"Above 200-SMA<br/>and RSI(2) below 5"} --> b3{"Volume ≤ 3× avg · IBKR re-check<br/>max 5, ≤ $2,000"} --> b4["Buy at next open, most oversold first<br/>+ GTC stop −15%"] --> b5["Exit: RSI(2) above 65 · step stop"]
  end
```

```mermaid
flowchart LR
  subgraph S3["3 · ORB SPY 0DTE options — 9:30am"]
    direction LR
    c1["15-min opening range"] --> c2{"Two 5-min closes outside<br/>→ call or put"} --> c3{"Range ≥ 0.2% · VWAP side<br/>9:45–12:00 · fill IV ≤ 1.25× model<br/>1 call + 1 put a day"} --> c4["Buy 0DTE option<br/>≤ 5 contracts"] --> c5["Exit: +50% profit lock in 25% steps<br/>· 200% Fib target · 3:55 flatten"]
  end
  subgraph S4["4 · Iron condor SPY — 3:45pm"]
    direction LR
    d1["SPY chain ~45 DTE"] --> d2{"Sell ~16-delta call + put<br/>$5 wings"} --> d3{"One new per 7 days<br/>max 3 open"} --> d4["Limit at mid,<br/>then toward natural"] --> d5["Exit: 50% of credit · loss 2× credit<br/>· 21 DTE"]
  end
  subgraph S6["6 · ORB credit spreads SPY 0DTE — 10:20am"]
    direction LR
    f1["60-min opening range ≥ 0.2%"] --> f2{"First 5-min close outside, 10:30–12:00<br/>→ sell the far-side $2 spread"} --> f3{"Mid credit ≥ $0.10<br/>max loss ≤ $500"} --> f4["Sell spread"] --> f5["Exit: buy back 3:50pm<br/>· expiry guard 3:57"]
  end
```

```mermaid
flowchart LR
  subgraph S5["5 · Trend Join Long — 9:50am"]
    direction LR
    e1["Gap ≥ 3% S&P 500 names above 200-SMA<br/>scans 9:55–12:55"] --> e2{"New high of day above<br/>yesterday's + premarket high<br/>rel. volume ≥ 2×"} --> e3{"≤ $2,000 · max 5 open<br/>5 a day · 1 per symbol"} --> e4["Buy + stop at<br/>low of day − 1%"] --> e5["+0.75R sell ⅓ · +1R breakeven<br/>· swing-low trail · 3:51 flatten"]
  end
  subgraph S7["7 · Stock ORB + Time Machine — 9:30am"]
    direction LR
    g1["Yahoo S&P 500 scan<br/>every 5-min bar"] --> g2{"First 5-min close above<br/>the 15-min range high<br/>9:45–3:30"} --> g3{"Confirmed on IBKR bars<br/>$50 a trade · $150 a day · 3 a day"} --> g4{"Time Machine leans<br/>toward the target?"} --> g5["Bracket: buy + stop<br/>at range mid + 2R target"] --> g6["Exit: stop · target<br/>· 3:55 flatten"]
    g4 -- "no" --> g7["Skip, recorded in the reports"]
  end
```

### Profit-locking step stop (MA-crossover, RSI(2))

Once a position is up 30%, its stop moves up to +15% profit, then follows
15 points behind each further 15% step. It never comes back down. Bought
100 shares at $10 ($1,000):

| Gain reaches | Stop moves to | Locked-in value |
|---|---|---|
| (entry) | −10% ($9.00); RSI(2) −15% ($8.50) | $900 / $850 |
| +30% ($13.00) | +15% ($11.50) | $1,150 |
| +45% ($14.50) | +30% ($13.00) | $1,300 |
| +60% ($16.00) | +45% ($14.50) | $1,450 |
| +75% … | +60% … | … |

Below +30% the entry stop stays in force. Since 2026-11-03 (owner's rule),
in place of +11% → +10% in 10% steps: in
[scripts/step_lock_test.py](scripts/step_lock_test.py) (MA-crossover on its
watchlist, 2010–2026) the old lock sold 115 winners early — profit factor
2.24 / 1.56 on the first 60% / last 40% of the years vs 2.58 / 1.95 with
the new one, about the same as no lock at all. RSI(2) trades rarely reach
+30% (5-day average hold), so it changes nothing there.

- **Stocks (MA-crossover, RSI(2)):** `run_step_stop_bot` checks every ~60s
  from 9:30am to 4:00pm (`StepStopTradingBot`, starts 9:25am) and raises
  the stop order at IBKR, so an intraday spike that fades still locks in
  its step. Uses client ID 1 (the ID that placed the stops) — don't run
  the MA/RSI(2) bots by hand while it's running.
- **ORB uses its own step-up** (starts at +50%, 25% steps — see #3): 10%
  steps were too tight for 0DTE option premiums in the backtest (profit
  factor 0.98).
- Not applied to Trend Join (its own breakeven + swing-low trail) or the
  iron condor (short premium; already closes at 50% of max profit).
- Settings: `STEP_STOP_ENABLED`, `STOCK_LOCK_TRIGGER_PCT`, `STOCK_LOCK_STEP_PCT`,
  `STOCK_LOCK_TRAIL_PCT`.

### 1. MA-crossover + consolidation retest

Code: [strategy/ma_crossover.py](src/tradingbot/strategy/ma_crossover.py),
[strategy/consolidation_retest.py](src/tradingbot/strategy/consolidation_retest.py)

- **Entry A — golden cross:** 20-SMA crosses above 50-SMA, **and** price
  above 200-SMA, 5-day avg volume ≥ 20-day avg, RSI(14) < 70, price above
  the 20-day rolling VWAP.
- **Entry B — consolidation retest:** 15-day range ≤ 6% → breakout close
  above it on ≥ 1.2× volume → within 5 bars, a dip back to the breakout
  level that closes back above it.
- **Exit:** death cross (20-SMA below 50-SMA), or RSI(14) goes above 80 and
  falls back below it; plus the broker-side stop (−10%, then the step-up
  profit lock from +30%).

### 2. RSI(2) mean-reversion

Code: [strategy/rsi2_mean_reversion.py](src/tradingbot/strategy/rsi2_mean_reversion.py),
[run_rsi2_bot.py](src/tradingbot/run_rsi2_bot.py)

- **Entry:** price above 200-SMA **and** RSI(2) < 5. Blocked if today's
  volume is > 3× the 20-day average (news-driven move, not a technical dip).
- **Exit:** RSI(2) > 65; plus the broker-side stop (−15%, `RSI2_STOP_LOSS_PCT`,
  then the step-up profit lock from +30%).
- **Universe:** fixed `RSI2_WATCHLIST` + an S&P 500 screen via yfinance (all
  ~500 names in one download; up to 20 RSI(2) buy hits, most oversold
  first). IBKR re-checks every candidate on its own bars before ordering.
  The screen is skipped on Fridays to avoid weekend-gap risk. Runs after
  the close, so orders fill at the next open. IBKR's top-movers scan
  (`RSI2_SCAN_TOP_MOVERS`) is off since 2026-11-03: its non-S&P 500 picks
  lost −$720 in 4 trades live (CBIO −$577), and the rules are only
  backtested on the S&P 500.
- **Why a 15% stop** (since 2026-11-03, was the shared 10%):
  [scripts/rsi2_loss_cut_test.py](scripts/rsi2_loss_cut_test.py) replays
  the live rules on the S&P 500, 2011–2026. Profit factor 1.24 / 1.21 on
  the first 60% / last 40% of the days, vs 1.20 / 1.16 at 10%: most 10%
  stop-outs were dips that recovered (196 of them, −$39.7k). 20% or no stop
  wasn't better on both halves, and the test can't see stocks that crashed
  out of the index. Time exits, the 5-day-SMA exit, a sector cap and
  skipping big one-day drops didn't help.
- **Entry order:** exits first, then buys lowest RSI(2) first, so limited
  slots (max 5) go to the most oversold setups.

**Sizing for #1 and #2:** 1% account risk per trade, capped at $2,000
notional per position (`MAX_POSITION_VALUE`), broker-side **GTC** stop
(−10% MA-crossover, −15% RSI(2); cancelled automatically when the bot
sells), max 5 positions each.

### 3. Opening Range Breakout (SPY and QQQ 0DTE options)

Code: [options/orb_strategy.py](src/tradingbot/options/orb_strategy.py),
[run_orb_bot.py](src/tradingbot/run_orb_bot.py)

- **Symbols:** `ORB_SYMBOLS` = SPY,QQQ, each traded independently with its
  own trades-per-day limit (the daily loss limit covers both). QQQ was added
  2026-11-24, once the account had its Nasdaq market data. IWM was dropped
  2026-09-29: no exit variant made it profitable over 4 years (PF 0.94-0.99).
- **Opening range:** high/low of the first 15 minutes.
- **Entry (since 2026-10-02):** a call when **two consecutive completed
  5-min bars close above the range** (a put: below), and only if:
  - the range is at least **0.2%** of the day's open;
  - the breakout bar closed on **VWAP's side** (calls above, puts below);
  - it's **before 12:00**;
  - recent fills aren't priced more than **1.25×** the VIX-calibrated
    estimate (`ORB_IV_PAUSE_RATIO`) — the edge depends on option prices;
  - **this** option's ask isn't priced above **1.25×** that estimate
    (`ORB_ENTRY_MAX_IV_RATIO`, since 2026-11-09; 0 turns it off). A guard,
    not backtested: the 11-06 741C at 1.55× lost its whole premium, and
    every other entry under these rules was 0.61–1.24×.
  One call and one put per day at most; no re-entries.
- **Exits** (first one hit):
  - **Step-up profit lock:** once the option is up 50%, its stop moves to
    +25%, then follows 25% of entry behind each further 25% step —
    bought $1.00: $1.50 → stop $1.25, $1.75 → $1.50, $2.00 → $1.75.
    Never moves down; the peak is saved in the journal, so a restart
    keeps it.
  - **Fibonacci target (since 2026-10-05):** sell when SPY reaches the
    **200% extension** of the opening range (calls: range high + 1×
    range; puts: range low − 1× range) — `OPTIONS_FIB_TARGET_EXT`.
  - **3:55pm flatten**, with the 3:57pm expiry guard as backup.
  - No stop below entry and no VWAP exit: max loss = premium paid.
- **Backtest of this setup** ([scripts/orb_research_tests.py](scripts/orb_research_tests.py),
  999 SPY sessions Oct 2022–Oct 2026, option prices calibrated to real
  fills via the VIX): profit factor **1.56**, +$81k on $100k, 70% of
  trades win, max drawdown **−3.8%**. Still positive at $0.05/share
  slippage (1.34) and with options 25% pricier than estimated (1.14).
  Without the 200% target: PF 1.51, max drawdown −7.2%. Nearer Fibonacci
  targets hurt (127.2%: PF 0.95; 161.8%: 1.25); a 261.8% target in place of
  the step-up lock scored highest (PF 1.65) but gives up the profit lock
  (`--fib` in [scripts/orb_research_tests.py](scripts/orb_research_tests.py)).
- **Why these rules:** see the
  [2026-10-01 ORB loss analysis](analysis/2026-10-01_orb_loss_analysis/).
  Live 9/14–10/1 lost −$1,796; the VWAP exit caused all of it, and the
  old backtest priced 0DTE options ~1.4× too cheap. The entry filters
  come from published practitioner rules (Option Alpha, Quantish, SPXXL,
  Kay Capitals), not from searching our own data.
- **Rejected after testing:** fixed premium stops (−20%/−30%/−50%), the
  stocks' 10% step stop, a +50% target, VWAP exit, re-entry (new
  high/low or VWAP pullback), a daily loss limit, and the options.cafe
  rules (+100%/−50%/3:30pm: PF 1.11–1.16, fragile). All remain in
  settings, switched off. Re-tested 2026-11-03 after the full-premium
  losses of Oct 2 and Oct 7 ([scripts/orb_loss_cut_test.py](scripts/orb_loss_cut_test.py),
  chosen on the first 60% of sessions, judged on the rest): time stops
  (sell at 11:00–14:00 if still below entry) and −40% to −70% premium
  stops all scored below the current rules on the first 60% (PF 1.57),
  and none beat them on the rest (1.53). A 12:00–13:00 time stop held up
  better only if options are 25% pricier than estimated (PF 1.26–1.33 vs
  1.12) — the case the IV pause above already guards against. Re-tested
  2026-11-09 after the 11-06 full loss ([scripts/orb_structure_test.py](scripts/orb_structure_test.py)):
  debit spreads ($2/$3/$5 wide) scored PF 0.95–1.30 on the last 40%, with
  about the same loss on a failed breakout; 1–2 day options cut
  full-premium losses from 22% of trades to 1–3%, but winners shrank as
  much (PF 1.00–1.16 on the first 60%, net about a third). Same-day single
  options stay; risk is cut with contracts instead.
- One position per symbol at a time, max 5 contracts (10 until
  2026-11-09: `OPTIONS_MAX_CONTRACTS_PER_TRADE`); exits checked
  every 60s, and **every 5s once its profit lock is active** (since
  2026-10-13, when an option fell through its $0.99 lock to $0.91 between
  60s checks), using streaming quotes. Entry bars
  are fetched once per completed 5-min bar, inside IBKR's pacing limit. Open positions are recovered from the journal if the
  process restarts.

### 4. Iron condor (SPY)

Code: [options/iron_condor.py](src/tradingbot/options/iron_condor.py),
[run_iron_condor_bot.py](src/tradingbot/run_iron_condor_bot.py)

- **Entry:** sell ~16-delta call and put, buy $5-wide wings, ~45 DTE. At
  most one new condor every 7 days, max 3 open.
- **Exit (first hit):** 50% of credit captured, loss = 2× credit, or 21 DTE.
  Closing orders step from the mid toward the natural price (3 attempts,
  re-quoted); opening orders try the mid, then halfway to the natural
  credit. Strikes come from those actually listed for the expiry.
- Max 10 contracts per trade. SPY only (`CREDIT_SPREAD_SYMBOLS`). QQQ is
  blocked (no Nasdaq market data subscription). IWM option quotes were
  confirmed live on 2026-09-28, but IWM condors haven't been re-tested
  since earlier 4-leg orders failed to fill.

### 5. Trend Join Long (S&P 500 intraday gap-and-go)

Code: [strategy/trend_join.py](src/tradingbot/strategy/trend_join.py),
[run_trend_join_bot.py](src/tradingbot/run_trend_join_bot.py). Source:
[Humbled Trader — AI trading bot with Claude + IBKR](https://www.humbledtrader.com/blog/ai-trading-bot-claude-ibkr/)

- **Prefilter** (yfinance, at 9:55, 10:25 … 12:55): S&P 500 names whose
  open gapped ≥ 3% above yesterday's close **and** whose close yesterday
  was above the 200-SMA; top 20 by gap size.
- **Entry** (every completed 5-min bar, 10:05–3:30) — all must pass:
  - price above yesterday's high
  - price above today's premarket high (4:00–9:30)
  - bar closes at a new high of day
  - relative volume ≥ 2× (cumulative volume vs. the 14-day average at the
    same time of day)
- **Exit:**
  - initial stop = low of day − 1% (never more than 10% below entry),
    placed at IBKR together with the entry
  - +0.75R → sell ⅓ (R = entry − initial stop)
  - +1R → stop to breakeven
  - after breakeven → trail stop 1¢ under 5-min swing lows (2 bars each side)
  - 3:51pm → flatten everything
- **Limits:** $2,000 per position, max 5 open, max 5 trades/day, one entry
  per symbol per day. Never trades symbols on the other watchlists or
  already held.
- No backtest — the article's own backtest doesn't transfer to live
  execution; paper-trade it for at least 2 weeks before judging it.

### 6. ORB credit spreads (SPY and QQQ 0DTE, paper experiment since 2026-10-02)

Code: [options/credit_orb.py](src/tradingbot/options/credit_orb.py) (rules,
shared with the backtest), [run_credit_orb_bot.py](src/tradingbot/run_credit_orb_bot.py).
Source: Option Alpha and Quantish published SPX 0DTE ORB research
(~87–89% win rate, PF 1.3–1.44) — see
[analysis/2026-10-01_orb_loss_analysis](analysis/2026-10-01_orb_loss_analysis/).

- **Symbols:** `CREDIT_ORB_SYMBOLS` = SPY,QQQ (QQQ since 2026-11-24). Each has
  its own range, breakout and one spread a day; the daily loss limit covers both.
- **Opening range:** the first 60 minutes (9:30–10:30); must be at least
  0.2% of the open.
- **Entry:** the first completed 5-min close outside the range between
  10:30 and 12:00, one trade a day. Breakout up → **sell a put spread**
  with the short put at/below the range low; breakout down → **sell a
  call spread** with the short call at/above the range high. $2 wide.
- **Minimum credit:** the spread's mid credit must be at least $0.10
  (`CREDIT_ORB_MIN_CREDIT`), or the breakout is skipped for the day — the
  log says `credit 0.06 below minimum 0.10 — skipping` (as on 2026-10-14).
  Below that, the premium doesn't cover the risk of the $2 width.
- **Exit:** hold; bought back at 3:50pm (SPY options settle in shares, so
  nothing is left to expire; the 3:57pm expiry guard is the backup). If the
  long leg has no bid (worthless, common near the close), only the short
  leg is bought back and the long leg is left to expire worthless.
- **Size:** max loss (width − credit) ≤ $500 per trade
  (`CREDIT_ORB_MAX_LOSS_DOLLARS`), ≤ 10 contracts.
- **Why it's an experiment:** the idea is to earn time decay instead of
  paying it (the long-option ORB's weakness). Our Black-Scholes backtest
  can't judge it — it has no option smile, so it undercounts the premium
  of out-of-the-money puts and shows a loss
  ([scripts/credit_orb_backtest.py](scripts/credit_orb_backtest.py)). The
  bot records both legs' real bid/ask every ~5 minutes
  (`credit_orb_marks`) to build the data to judge it properly.

### 7. Stock ORB (S&P 500 intraday, paper experiment since 2026-10-27)

Code: [strategy/stock_orb.py](src/tradingbot/strategy/stock_orb.py) (rules,
shared with the backtest, and the adapter to the vendored Time Machine),
[run_stock_orb_bot.py](src/tradingbot/run_stock_orb_bot.py). Source: the
published rules of Jake Schincariol's
[day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
pack (MIT), run as published — all values are the pack's defaults — plus
one addition of the owner's (2026-10-29): the Time Machine gate below.

Each breakout, in order: **scan → confirm on IBKR → Time Machine → trade
only if it agrees → bracket order → stop / target / 3:55 flatten.**

- **Entry:** 15-min opening range (9:30–9:45). The first 5-min bar that
  *closes* above the range high (a wick doesn't count), ending 9:45–3:30.
  Long only. Every 5-min bar the bot scans the S&P 500 on Yahoo (the pack
  scans ~5,900 stocks — too many for IBKR's or Yahoo's limits every 5
  minutes), ranks fresh breakouts by dollars traded, and re-checks each on
  IBKR's own bars before buying.
- **Exit:** stop at the range midpoint, target at 2R, both at IBKR as a
  bracket (one cancels the other); anything left is sold at 3:55pm.
- **Risk (trader-risk defaults):** $50 per trade, $150 of stop-risk a day,
  3 trades a day, $4,000 max position, one entry per symbol per day. Skips
  the MA/RSI(2) watchlists, anything already held (manual positions
  included) and Trend Join's symbols.
- **Time Machine gate:** before each entry the bot runs the pack's
  own Time Machine — vendored verbatim in
  [vendor/timemachine.py](src/tradingbot/vendor/timemachine.py) with its
  MIT license and its 47 tests — on that trade: 10,000 simulated
  rest-of-day paths built from the stock's last 60 days of 5-min bars, plus
  the same rule on every past session, up to the 3:55pm flat-by; the full
  report goes to the log. **The trade is placed only when the Time Machine
  agrees** — its verdict "Leans toward the target" or "Strongly toward the
  target" (the target's share of the replays that hit a side beats
  break-even, 1/(1+R) = 33% at 2R, by 5+ points). Coin flips, leans toward
  the stop and refusals (e.g. under 20 full sessions of data) are skipped.
  At most 10 candidates are checked per 5-min bar (one Yahoo request each).
  Every check, traded or skipped, is in the daily, weekly and monthly
  reports ("Stock ORB — Time Machine checks") and the daily review.
  `STOCK_ORB_TM_FILTER=false` turns the gate off (report-only).
- **Why it's an experiment:** our backtest of the published rules on 60 days
  of S&P 500 5-min data ([scripts/stock_orb_backtest.py](scripts/stock_orb_backtest.py))
  shows no edge — about −0.08R per trade over ~16,000 triggers, and
  −$1,044 for the 3-a-day version at these sizes. The owner chose to run it
  as published and judge it on real fills.
- **Gate backtest** ([scripts/stock_orb_tm_backtest.py](scripts/stock_orb_tm_backtest.py),
  run 2026-10-30): the Time Machine on all 10,074 triggers of Sep 4 – Oct 30,
  each run on only the sessions before its date. It agreed with 344 (3.4%),
  and those did *worse* than the ones it rejected: −0.26R vs −0.16R per
  trade, in both halves of the period. The live bot's day (3 trades, $150
  budget) lost −$256 gated vs −$661 ungated over 40 days, but the average
  per trade was the same (−0.16R vs −0.15R) and the halves disagreed, so
  that difference is noise. No evidence the gate adds an edge; it is kept
  because the owner asked for it, and the live checks in the reports will
  show how it does on real fills.

### 8. ORB-0DTE-HP (SPY and QQQ 0DTE options, 5-minute candles, paper experiment)

[run_orb_hp_bot.py](src/tradingbot/run_orb_hp_bot.py), rules in
[options/orb_hp_strategy.py](src/tradingbot/options/orb_hp_strategy.py).
Each completed 5-minute candle is judged a few seconds after it closes, for
SPY and QQQ separately (`ORB_HP_SYMBOLS`, QQQ since 2026-11-24): each symbol has
its own one trade a day, and the daily loss limit covers both.

| | Buy a **call** when, on one candle | Buy a **put** when, on one candle |
|---|---|---|
| 9 EMA | close above | close below |
| 50 SMA | close above | close below |
| 200 SMA | close above | close below |
| Session VWAP | close above | close below |
| MACD (12, 26) vs its signal line (9 EMA of the MACD) | crosses above on this candle | crosses below on this candle |
| MACD vs 0 | above | below |
| **Sell** | at 3:55pm | at 3:55pm |

- **One trade a day:** a call **or** a put, whichever signal comes first
  between 9:35 and 11:00am (`ORB_HP_FIRST_ENTRY_TIME`,
  `ORB_HP_LAST_ENTRY_TIME`), held to 3:55pm. Never a call and a put at the
  same time: a signal only counts while nothing is open.
- **Contract:** 0DTE, strike nearest SPY (`ORB_HP_OTM_PCT`), never one
  another bot already holds. `ORB_HP_SIDES`: `CP` both (default), `C`, `P`.
  `ORB_HP_EXIT=candle` sells on the first opposite-colour candle instead
  (the backtest below shows why that's off).
- **History:** the 200 SMA needs about 2.5 sessions of 5-minute candles, so 5
  days are fetched; the VWAP still resets every session.
- **Rules tab** (its own card): 0.5% of capital, max 2 contracts, 1 trade a
  day (calls and puts together); stop loss, step stop, profit target, max
  premium and daily loss limit off by default.
- **Journal:** its own table `orb_hp_positions`; client ID
  `ORB_HP_CLIENT_ID` (91).

**Backtest** ([scripts/orb_hp_backtest.py](scripts/orb_hp_backtest.py);
cached 5-minute SPY and VIX bars, `--update` appends newer ones from IBKR;
options priced with the ORB backtest's VIX-calibrated Black-Scholes; $0.02 a
share slippage and $0.65 a contract per side). 2022-10-03 to 2026-09-25, 999
days, per contract:

| Version | Trades | Win % | Avg | PF | Total | Max DD |
|---|---|---|---|---|---|---|
| **Live: 1 a day before 11am, held to 3:55pm** | 302 | 42% | +$22.14 | 1.39 | +$6,685 | −$1,693 |
| Calls only | 196 | 46% | +$26.20 | 1.53 | +$5,135 | −$1,276 |
| Puts only | 106 | 34% | +$14.63 | 1.21 | +$1,550 | −$1,682 |
| 1 a day before 11am, sold on the first opposite-colour candle | 302 | 31% | −$3.41 | 0.79 | −$1,031 | −$1,588 |
| Up to 6 a day to 3pm, sold on the first opposite-colour candle | 1,310 | 24% | −$5.46 | 0.60 | −$7,155 | −$7,673 |

Live rules by year: 2022 (Oct–Dec) +$1,391 (PF 3.64), 2023 +$1,437 (1.41),
2024 +$2,366 (1.82), 2025 +$499 (1.09), 2026 to Sep +$991 (1.22); 30 of 48
months profitable. A step stop (+10% for each +20%) cut it to +$901: it sells
most trades within half an hour, before the trend pays. Selling on a retest
of the 9 EMA lost money for puts. Caveat: there are no historical option
quotes on this account, and a six-hour hold of a same-day option depends on
how fast it decays, which the pricing model may misjudge. Treat it as a
paper experiment.

### How the strategies stay out of each other's way

- MA-crossover and RSI(2) watchlists don't overlap; RSI(2)'s S&P 500
  screen excludes the MA watchlist. Both use client ID 1, so they run one after
  the other in the same 4:30pm job (`RSI2TradingBot` in run_task.py), never at
  the same time.
- **Manual trades are never touched.** MA-crossover and RSI(2) record
  every position they open (`stock_ownership` table) and only manage
  those. Any other held stock — bought manually or by another strategy —
  is never sold by a bot, and no bot buys more of it (IBKR merges shares
  into one position). See [ownership.py](src/tradingbot/ownership.py).
- Trend Join skips both watchlists and any symbol already held, and
  records its positions in the journal (`trend_join_positions`) so RSI(2)
  never treats them as its own.
- Each long-running process has its own IBKR client ID (orders can only be
  modified by the client ID that placed them):

  | Client ID | Used by |
  |---|---|
  | 1 | MA-crossover, RSI(2) (4:30pm), step-stop manager (9:30am–4:00pm) |
  | 90 | Expiry guard (3:57pm) |
  | 93 | Stock ORB |
  | 95 | ORB credit spreads |
  | 96 | Iron condor |
  | 97 | Trend Join |
  | 98 | ORB |
  | 99 | Snapshot reports |

## Reports

`run_snapshot` writes HTML to `REPORTS_DIR`, in a year/month/day tree. Reports,
daily reviews and `analysis/` stay on the computer that made them: they're not in
git, so a new install starts with an empty dashboard and never shows another
account's results. Each paper account has its own folder
(see [Switching to a new paper account](#switching-to-a-new-paper-account));
the current one is `reports/DUR356762/`, and the old account's reports stay
in `reports/2026/...`:

```
reports/DUR356762/2026/11/16/snapshot_2026-11-16_premarket.html   (daily, per day)
reports/DUR356762/2026/11/weekly_2026-11-20.html                  (weekly/monthly, per month)
```

- **Daily** — 8:00am premarket and 4:30pm postmarket: open orders, open
  positions with unrealized P&L (average price per share, options too),
  positions closed today (average bought and sold price per share and net
  P&L — the bought price is worked out from IBKR's realized P&L, so it
  includes the opening commission), account P&L,
  total balance, YTD P&L (vs. `ACCOUNT_STARTING_BALANCE`), and a
  **stop-loss coverage** table (each stock's owner and working stop, with
  an UNPROTECTED warning for any bot position missing one, plus a warning
  for any stop order left on a position that no longer exists). Also a
  **Fibonacci levels** table for SPY and each held stock: 20-day swing
  high/low, 38.2/50/61.8% retracements, 127.2/161.8% extensions, and where
  price sits (computed from IBKR daily bars — the API can't read chart
  drawings).
- **Weekly** — Fridays after the close (Mon–Fri).
- **Monthly** — last trading day of the month after the close.
- **P&L by strategy** (all three reports) — closed trades, wins, win % and
  realized P&L per strategy for the day / week / month, plus a total
  ([strategy_pnl.py](src/tradingbot/strategy_pnl.py)). Strategies with
  their own journal (the option strategies, Trend Join, ...) are read from
  it (option P&L before commissions); MA-crossover and RSI(2) come from
  IBKR's stock fills (after commissions), matched to the bot that bought
  them; anything else — e.g. your own manual trades — is "Manual / other".
  Closed trades only: open positions stay in the positions table.
- **Stock ORB — Time Machine checks** (all three reports) — every breakout
  the Time Machine checked before an entry: entry / stop / target, its odds
  (target first, stop first, neither), average R, the past-sessions
  history, its verdict, the decision (traded / skipped / not filled) and
  the trade's result; with a count line ("N checked, N agreed, N traded, N
  skipped") and the traded P&L.

## Dashboard

`<REPORTS_DIR>/dashboard.html` puts everything on one page. Normally you see
it through the control server at **http://127.0.0.1:8765**, which opens it
by itself at 8am on weekdays on the **Bot controls** tab. It's rebuilt:

- at 8:00am by the control server and by the premarket snapshot;
- at 4:30pm by the postmarket snapshot (and after the 4:50pm review);
- whenever you double-click the **Trading dashboard** app on the Desktop
  (built by install.sh with `osacompile`; it runs `run_dashboard --open`), which always opens it through the server: if
  the server isn't running it starts one in the background
  (`--open --now --idle 30`), so the buttons work at the weekend too. Only
  if that fails does it open the file.

An open dashboard tab reloads itself whenever it's rebuilt, so a tab left
open overnight shows the new day once the server starts at 8am; no second
tab is opened. Opened as a file (`file://`) everything works except the
Bot controls tab, which then says how to reach the server.

The page is read-only apart from the Bot controls tab: it reads the
journal, the reports, `analysis/` and `logs/`, never IBKR, and the data is
embedded in the file. Not committed (`.gitignore`); every number in it is
already in the journal and the reports. `ACCOUNT_START_DATE` hides logs,
reviews, studies and reports dated before the current paper account's first
day (the files stay where they are).

| Tab | Shows |
|---|---|
| Bot controls | Start / Pause / Stop for each strategy and for all at once, with each one's status, today's P&L, open positions and next run (see [Bot controls](#bot-controls-start--pause--stop)) |
| Overview | Account value and P&L since the start, realized today / this week / this month / all time, largest drop, account value and realized P&L per day (hover for the breakdown), the latest review's summary, and anything that needs attention (a bot's own errors in its latest log, a condor expiring within a week, no snapshot for days) |
| Strategies | Per strategy for a chosen period: trades, win rate, realized, average win / loss, profit factor, best / worst, and a running total chart |
| Daily · weekly · monthly | Realized P&L per day, week or month, split by strategy, with links to that period's snapshot / weekly / monthly reports |
| Trades | Every closed trade, filterable by period, strategy and symbol, sortable |
| Open positions | What the journals say is open (live prices: the latest snapshot) |
| Time Machine | Stock ORB's checks: per day and each one with its verdict and decision |
| Reports | Every snapshot, weekly and monthly report, by month, plus the one-off studies in `analysis/` |
| Daily reviews | Each 4:50pm review, rendered |
| Bot health | The **readiness check** (see below), then each bot's log for the last 15 days: ran cleanly / warnings / errors. IBKR's own notices (a cancelled order, a brief disconnect, market data messages) count as warnings; so do "TWS refused the connection" lines when a later connection in the same log succeeded (a retry or a rerun), and everything in the readiness check's log (its findings are in its own list). Errors are lines the bots' code logged at ERROR |

Built by [dashboard.py](src/tradingbot/dashboard.py) (data) and
[dashboard_page.html](src/tradingbot/dashboard_page.html) (the page);
`python -m tradingbot.run_dashboard [--open]` by hand. Its realized P&L per
strategy is the reports' own ([strategy_pnl.py](src/tradingbot/strategy_pnl.py));
[tests/test_dashboard.py](tests/test_dashboard.py) checks they match.

## Bot controls (Start / Pause / Stop)

The first dashboard tab, served by a small local server. A status bar at
the top shows the overall state ("All strategies running", "Paused: no new
trades", ...) with **Start all / Pause all / Stop all**; below it, one card
per strategy with its status, today's realized P&L, open positions, next
run and its own three buttons. The expiry guard and step stop are listed as
always on: they protect open positions and have no buttons.

| Button | New trades | Open positions | Next scheduled start |
|---|---|---|---|
| **Start** | yes | managed as usual | runs |
| **Pause** | no | still managed: stops, profit locks, targets, the 3:55 flatten | runs, stays paused |
| **Stop** → keep positions | no | managed until they close, then the bot exits | exits straight away |
| **Stop** → close at market | no | closed now with the bot's own exit code, then it exits | exits straight away |

Stop on a strategy with open positions asks which of the two you want. A
choice lasts until you press Start (no daily reset).

**How the bots obey.** [control.py](src/tradingbot/control.py) keeps one
mode per strategy in `data/control.json` (`CONTROL_PATH`, gitignored,
written atomically). Every trading bot reads it each tick: no entry unless
the mode is *run*; on *stop* it exits once flat; on *stop + close* it closes
through its own exit path (ORB `check_exit`, credit ORB `close_spread`,
condor `manage_position`, Stock ORB and Trend Join `flatten`). RSI(2) and
MA-crossover stocks are sold by the step-stop bot during market hours —
only client 1 can cancel their stops — or by their own 4:30pm run
([stock_close.py](src/tradingbot/stock_close.py)); only symbols the
strategy owns in `stock_ownership` are ever sold. **If the control file
can't be read, every strategy counts as paused**: a broken file never lets
a paused bot trade.

**The server** ([run_control_server.py](src/tradingbot/run_control_server.py),
Python standard library only) listens on `127.0.0.1:CONTROL_PORT` (8765)
and never places orders. It serves the dashboard, `/controls` (the panel on
its own, if there's no dashboard yet), `/api/state` (`?light=1`: the
dashboard build only), `/api/ping`, `POST /api/control` and `POST /api/update`
(Update now; see [Releases and updates](#releases-and-updates)), plus files
under `reports/` and `analysis/` only. While the market is open
a button press also starts the bot that has to act: Start on an all-day bot
that isn't running, or Stop + close on one that isn't (the step-stop bot for
RSI(2) / MA-crossover; the condor bot, which has its own client ID).

**Security.** Bound to 127.0.0.1, so other computers can't reach it. A POST
must carry this server's Host and Origin, a JSON body and an
`X-Bot-Control: 1` header, so another website open in your browser can't
press the buttons (cross-site requests and DNS rebinding are refused).

**Hours.** The `BotControlServer` launchd job runs it Monday–Friday from 8am
(and at log-in, if that's between 8am and 6pm) to 6pm New York time, under
`caffeinate -i` so the Mac doesn't sleep meanwhile, restarted if it crashes
([run_task.py](src/tradingbot/run_task.py); by hand:
`python -m tradingbot.run_control_server [--open] [--now] [--until 18:00] [--idle 30]`).
Outside those hours each bot keeps the last mode, and the **Trading
dashboard** app starts a server on demand: `--now` opens the
page straight away, and `--idle 30` stops it after 30 minutes with no
dashboard tab checking in, except during Mon–Fri 8am–6pm, when it stands
in for the scheduled one (whose 8am start then finds the port taken,
rebuilds the dashboard and lets an open tab refresh itself). `/api/ping`
answers "up?" without counting as a page checking in.

**Load.** About 90 MB of memory (it builds the dashboard in-process). The job list (two `launchctl`
calls) is cached for 60 s. A dashboard tab in the background skips
the 5-second refresh and sends one light request a minute (`?light=1`, the
dashboard build only) so the 8am start can update it.

The panel is [control_panel.html](src/tradingbot/control_panel.html):
inlined into the dashboard at build time and served on its own at
`/controls`. Tests: [tests/test_control.py](tests/test_control.py).

## Rules tab (size, stops and limits per strategy)

The dashboard's **Rules** tab (next to Bot controls) sets how much each
strategy trades and how it protects itself, so the bots can be fitted to
the money in the account without editing `.env`.
[rules.py](src/tradingbot/rules.py); the page is
[rules_panel.html](src/tradingbot/rules_panel.html), built into the
dashboard like the controls panel.

**Capital the bots trade with.** A typed amount that every "% of capital"
rule is a % of, so the bots can trade part of the account. Blank means the
whole account (the behaviour before this tab). Never more than the account
holds: the bots use `min(capital, NetLiquidation)`.

**Per strategy.** Each strategy has its own card and its own values;
nothing is shared between strategies any more.

| Strategy | Rules |
|---|---|
| ORB | size (% of capital / $ per trade / fixed contracts), max contracts, max premium ($ option price or % of capital: skip the trade above it), stop loss (off / % of premium / $ per contract), first & step stop (% of entry or $ per contract), profit target, max trades per day (calls and puts together), daily loss limit |
| Credit ORB | size ($ max loss / % / fixed), max contracts, spread width, min credit, daily loss limit |
| Iron condor | size (% / $ at risk / fixed), max contracts, max open, wing width, profit target (% of credit), stop (x credit) |
| Stock ORB | size ($ / % at risk / fixed shares), max position, trades per day, target (x risk), daily loss limit (planned risk, as before) |
| Trend join | size, max position, max open, trades per day, ⅓ profit and breakeven points (x risk), daily loss limit |
| RSI(2), MA crossover | size, max position, max open, stop loss (% below entry / $ per share), first & step stop, daily loss limit |

**First & step stop.** "Once up *trig*, lock in *lock*; every further
*step*, raise the stop by *step*." With the defaults this gives exactly the
old ladder (`risk.ladder_stop`: ORB 50/25/25 and stocks 30/15/15, which
lock in 25% and 15%).

**Defaults are your current settings.** Each card starts from `.env` /
`config.py` (`OPTIONS_*`, `CREDIT_ORB_*`, `CREDIT_SPREAD_*`, `STOCK_ORB_*`,
`TREND_JOIN_*`, `RISK_PCT_PER_TRADE`, `STOP_LOSS_PCT`,
`RSI2_STOP_LOSS_PCT`, `STOCK_LOCK_*` and so on). Only
changed values are saved, to `data/rules.json` (`RULES_PATH`, gitignored,
never touched by updates), so a later `.env` change still applies to
everything not changed on the tab. Each card has Reset to defaults.

**Checks.** At most 5% of capital at risk per trade, 1–50 contracts, a stop
below 100%, a first stop that locks in less than its trigger, a min credit
below the width, and so on. The page shows each problem next to its field
and won't save; the server checks again (`POST /api/rules` refuses with
every problem). A broken file or a bad saved value is logged as an error
and that value falls back to its default, so a bot never trades on a bad
rule; the Rules tab and the readiness check say so.

**Preview.** Each card shows what the rules mean at the capital for an
example price you can change: contracts or shares, cost, worst case at the
stop, the step-stop table, and warnings such as "sizes to 0, won't trade"
or "above the max premium, skips". The top shows the most all the bots
could lose in one bad day.

**When changes apply.** Bots re-read the file when it changes (before each
entry; ORB and the step-stop job at every check). Size changes apply to new
trades. Stop loss and step-stop changes also reach open ORB, RSI(2) and MA
crossover positions within a minute; iron condor target and stop at the
next 3:45pm run; Trend join partial and breakeven on open positions.

**Daily loss limit.** No new entries for the rest of the day once that
strategy's realized P&L today (`strategy_pnl.py`) is at or below −limit.
It stops new trades only, so one open trade can still go past it. Every
strategy's limit starts Off and is only what you set on its card; RSI(2)
and MA crossover each have their own and no longer use
`MAX_DAILY_LOSS_PCT` (whose old kill switch never received the day's P&L).

**Report and server times.** A card at the bottom sets, in New York time:
the morning report (pre-market snapshot, 4:00–9:25am), the evening report
(post-market snapshot, 4:05–4:45pm, before the 4:50pm daily review that uses
it), and when the control server starts (4:00–9:25am) and stops
(4:05–11:30pm, after the start). Defaults are `scripts/schedule.json`'s
times and a 6pm stop. They're saved under `times` in `data/rules.json`
([schedule_times.py](src/tradingbot/schedule_times.py)). Saving a new
report or start time re-registers just those launchd jobs (`macos.register_all`), so it
applies from each job's next run; the server reads its hours each time it
starts, so a new stop time applies from its next start. Installing,
updating and the schedule check on the Bot controls tab all use these times.

**Change log.** Every save appends to `data/rules_log.jsonl`; the tab shows
the latest, and the daily review's facts get a "Rules tab" section (today's
changes and every rule that differs from the settings).

**Read-only** when the dashboard is opened as a file or the control server
is off: the page shows the rules saved when it was built, with the inputs
disabled. `GET /api/rules` and `POST /api/rules {"capital", "strategies"}`
use the same security checks as the buttons.

Tests: [tests/test_rules.py](tests/test_rules.py).

## Readiness check

"Is everything the bots need in place right now?", so a missing
subscription or a TWS setting shows up in seconds instead of as a skipped
trade hours later. [readiness.py](src/tradingbot/readiness.py), run by
[run_readiness.py](src/tradingbot/run_readiness.py) in its own process
(IBKR client `READINESS_CLIENT_ID`, 88), results in `data/readiness.json`.

**When.** At each control server start, so 8am on weekdays: after the
update check, with a macOS notification if anything fails. The 8am run
waits up to 10 minutes for TWS to accept connections (on Mondays it often
still needs its weekly log-in), so it doesn't report a problem that fixes
itself a minute later. Also from
**Run checks now** on the Bot health tab (`POST /api/readiness`, same
security checks as the buttons), or by hand:
`python -m tradingbot.run_readiness [--notify]` (exit code 1 if not ready).
Takes about 15–20 seconds.

**Checks.** Each one is pass / warning / fail / skip, with the fix in
plain words.

| Group | Check | Fails when |
|---|---|---|
| This Mac | Safe settings | `LIVE_TRADING=true`, or a live port (7496 / 4001) |
| This Mac | Trading rules | a saved rule on the Rules tab can't be used (warning when the capital is above the account value) |
| This Mac | Trade diary | `DB_PATH`'s folder is missing or not writable |
| This Mac | Scheduled tasks | a launchd job from `schedule.json` is missing, disabled, or its next run is off (the drift check) |
| This Mac | Mac wakes for the bots | no repeating weekday wake-up in `pmset -g sched` (warning; the installer sets one for 7:50am New York) |
| This Mac | Claude Code | `claude` not found (warning: the review is optional) |
| This Mac | Version | the update check failed, or a newer release exists (warning) |
| IBKR | TWS connection | can't connect to `IBKR_HOST:IBKR_PORT` (the rest are then skipped) |
| IBKR | Paper account | not a `DU…` account, or not the one in `DB_PATH` / `REPORTS_DIR` |
| IBKR | SPY, Nasdaq (AAPL), NYSE (JPM) prices | IBKR answers 354 / 10089 / 10090 / 10091 / 10167 / 10168 / 2186, or only delayed data; in market hours, no prices in 3 s (warning) |
| IBKR | SPY option prices | the same codes on a far out-of-the-money SPY put (OPRA) |
| IBKR | Price history | no 1-minute SPY bars |
| IBKR | Real account not logged in elsewhere | error 10197 on any request |
| IBKR | Orders allowed (N contracts) | a **what-if preview** (never sent) of an N-contract $0.01 option buy draws error 321 (read-only API) or 383 (size limit); N is the largest option order the Rules tab allows, at least 10 |

Outside market hours "live prices are flowing" can't be proven, so the
price checks pass on "no subscription errors", which IBKR sends at any hour.
A skip counts as not ready. If the IBKR part crashes, what it checked so
far is kept and the rest is marked skipped.

**Where.** Its full list at the top of **Bot health** (drawn live by the
control panel script into `#rd-root`), and a chip in the top right corner
of **Bot controls**, next to the version: Ready to trade / N problems /
Checking…, linking to Bot health.

Tests: [tests/test_readiness.py](tests/test_readiness.py).

## Daily review (4:50pm)

`DailyReviewBot` runs `run_task.py`'s daily review ([run_task.py](src/tradingbot/run_task.py)):

1. [run_daily_review.py](src/tradingbot/run_daily_review.py) gathers the
   day's facts (read-only): account and closed fills (avg bought/sold
   prices), realized P&L by strategy, every ORB trade with its fill price
   vs the model and a model replay of the day, the credit spread attempts
   and quote marks, Stock ORB's trades and every Time Machine check
   (traded or skipped, with its verdict),
   stock-strategy signals and orders,
   open positions/orders, and warnings/errors from every log →
   `analysis/daily/YYYY/MM/DD/facts_<date>.md`.
2. Claude Code runs headless with **read-only tools** (no writing, shell or
   web), reads the facts, the README, the last 5 reviews and the ORB loss
   analysis, and replies with a review — summary, per-strategy table,
   problems found, recommendations labelled **Fix now / Consider / Watch**,
   and what to watch tomorrow. The script saves it as
   `review_<date>.md` next to the facts (kept on this computer, not in git).

Nothing is changed automatically; recommendations are for you to approve.
The prompt is [scripts/daily_review_prompt.md](scripts/daily_review_prompt.md).

## Tools

- **S&P 500 scanner** (read-only, yfinance): top gainers/losers, unusual
  volume, and which names strategies #1 and #2 would buy right now.
  `python -m tradingbot.sp500_scanner [--top 20] [--save]` — `--save`
  writes the full scan to `scans/YYYY/MM/DD/sp500_scan_<date>.csv`, a
  separate tree from `reports/` (gitignored; local only). Runs daily at
  4:15pm (`SP500ScanBot`). Stocks Yahoo's batch download drops are
  re-requested up to twice (shared with Trend Join's and RSI(2)'s screens).
- **IBKR top movers check** (read-only): `python -m scripts.check_top_movers`
- **Backtests:** `scripts/backtest_report.py`, `rsi2_backtest_report.py`,
  `options_backtest_report.py`, `iron_condor_backtest_report.py`,
  `stock_orb_backtest.py` (Stock ORB on 60 days of S&P 500 5-min bars),
  `orb_loss_cut_test.py` (ORB time stops and premium stops),
  `rsi2_loss_cut_test.py` (RSI(2) stops, exits and filters on 15 years of the S&P 500),
  `step_lock_test.py` (the stocks' step-up profit lock, MA-crossover)
- **Time Machine** (any planned day trade, by hand; never places an order):
  `python -m tradingbot.vendor.timemachine run --symbol TSLA --date 2026-10-19
  --entry 364.18 --stop 358.32 --target 370.04 --entry-time "10:15 AM" --until 15:55`
  — add `chart` instead of `run` for an ASCII fan chart. See
  [vendor/README.md](src/tradingbot/vendor/README.md).
- **ORB exit comparison:** `python scripts/orb_exit_comparison.py --symbol SPY
  [--slippage 0.05]` — six exit-rule variants on 4 years of cached 5-min
  bars, with costs and a half-year breakdown.

## Setup

**New here?** Follow [docs/SETUP.md](docs/SETUP.md): a step-by-step guide,
no programming needed, from opening the IBKR account to the first report.
The one-click installer [Install-Trading-Bots.command](Install-Trading-Bots.command)
(attached to every GitHub Release as `Install-Trading-Bots-mac.zip` by
`scripts/release.py`; the zip keeps it executable) installs Apple's command
line tools (Git) and python.org's Python 3.12 if they're missing, clones the
repo into `~/trading-bot` (not Documents, which iCloud may sync), asks for
the Git name in a dialog and runs [scripts/install.sh](scripts/install.sh).
That does steps 1, 2 and 4 below in one go (packages, `.env`, tests, launchd
jobs in your Mac's time zone, a 7:50am weekday wake-up via `pmset`, and the
Desktop app). Double-click it again to repair; it keeps the clone and
`.env`. The steps below are the same thing by hand.

### 1. Python environment

Requires Python 3.11+. From `trading-bot/`:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Configure

```
cp .env.example .env
```

Edit `.env`: confirm `IBKR_PORT` matches your TWS/Gateway paper port (7497
for TWS paper, 4002 for Gateway paper). Every strategy parameter above is
configurable there — see `.env.example` for the full list. Never commit
`.env` — it's gitignored.

Account-level settings:

| Setting | What it does |
|---|---|
| `DB_PATH` | The journal (SQLite). One per paper account, e.g. `data/journal_DUR356762.db` |
| `REPORTS_DIR` | Where reports and the dashboard go, e.g. `reports/DUR356762` |
| `ACCOUNT_START_DATE` | The account's first day; the dashboard hides older logs, reviews and studies |
| `ACCOUNT_STARTING_BALANCE` | Baseline for YTD P&L in the reports |
| `CONTROL_PORT` / `CONTROL_PATH` | The control server's port (8765) and the Start / Pause / Stop file |

### Switching to a new paper account

Nothing old is moved or deleted; the new account gets its own journal and
reports folder.

1. Close everything on the old account (or let it close), then log TWS in
   with the new paper user. TWS keeps API settings per user: set them again
   (step 3 below) and check the precautionary order size limit.
2. Share market data with the new paper user (step 3, item 4) and log out
   of TWS and back in.
3. In `.env`: `DB_PATH=data/journal_<account>.db`,
   `REPORTS_DIR=reports/<account>`, `ACCOUNT_START_DATE=<first trading
   day>`, and `ACCOUNT_STARTING_BALANCE` if it isn't $1,000,000.
4. The next 8am run builds the new (empty) reports and dashboard.

### 3. IBKR paper account

1. Log into a paper trading account in TWS or IB Gateway.
2. Enable API access: File → Global Configuration → API → Settings →
   check "Enable ActiveX and Socket Clients", confirm the port matches
   `.env`, and add `127.0.0.1` to trusted IPs.
3. Leave TWS/Gateway running whenever the bots run — they connect locally.
4. Market data: the live account subscribes to NYSE (Network A/CTA) and
   NASDAQ (Network C/UTP) level 1 for the API (non-professional; Network B
   and options were already there), shared with the paper account
   (Settings → Paper Trading Account). Without them IBKR's intraday bars for
   NYSE/Nasdaq stocks arrive ~15 minutes late (`Error 10089`). Don't stay
   logged into the live account (TWS, IBKR Desktop, mobile app) during market
   hours: the shared data then goes to that session and the paper bots get
   `Error 10197 No market data during competing live session`. A paper user
   only gets the subscriptions of the live username it belongs to; after
   switching sharing on, log TWS out and in. Until it works, IBKR answers
   `Error 10168` / `2186` (stocks) and `354` (options), and the ORB bot falls
   back to 1-minute historical bars for its exits.
5. Order size: TWS's **Global Configuration → Presets → Precautionary
   Settings** caps the size of each order (a new user starts at 5). The
   condor bot sends up to `CREDIT_SPREAD_MAX_CONTRACTS_PER_TRADE` (10)
   contracts at once; anything above the cap is rejected with `Error 383`.

### 4. Scheduling

Each entry in [scripts/schedule.json](scripts/schedule.json) becomes a
launchd job (a LaunchAgent, `~/Library/LaunchAgents/com.tradingbots.<name>.plist`)
that runs `python -m tradingbot.run_task <name>`
([run_task.py](src/tradingbot/run_task.py)); logs go to
`logs/<bot>_<date>.log`, and anything launchd itself prints to
`logs/launchd_<name>.log`. Jobs run from the repo folder, wherever it is.

- **One source of truth:** `schedule.json` lists every task and its New
  York time. To change a time, edit it there and run
  `.venv/bin/python -m tradingbot.macos register` (the installer and updates
  run the same). `macos status` lists each job's state and next run;
  `macos remove` deletes them all.
- **Time zones:** each New York time becomes this Mac's wall-clock time and
  weekday (a Mac in India gets the 4:50pm review at 3:20am Tuesday–Saturday).
  launchd follows the Mac's clock, so a Mac on New York time needs nothing at
  daylight-saving changes. When New York and the Mac change on different
  dates, the control server sees the drift at its 8am start and
  re-registers the jobs (all but the ones running).
- **Sleep:** launchd runs a job that came due while the Mac slept as soon as
  it wakes. The installer sets `pmset repeat wakeorpoweron` for 7:50am New
  York on weekdays, and the control server runs under `caffeinate -i` from
  8am to 6pm. A laptop with its lid closed still sleeps.
- **Drift warning:** the control server compares each job's next run with
  `schedule.json` and shows "A bot's start time is off" on the Bot controls
  tab when one differs by more than a minute.

## Safety

- Every bot refuses to trade on an account whose ID doesn't start with
  `DU` (IBKR paper) unless `LIVE_TRADING=true` is set in `.env`.
- Every signal, order, and position is logged to `data/journal.db` (SQLite).
- Hard caps: $2,000 per stock position; 5 contracts per ORB trade
  (`OPTIONS_MAX_CONTRACTS_PER_TRADE`), 10 per condor and credit spread.
- **Start / Pause / Stop** from the dashboard (see [Bot controls](#bot-controls-start--pause--stop)):
  an unreadable control file pauses every strategy; the server only listens
  on 127.0.0.1 and refuses requests from other websites; *close at market*
  only ever sells a strategy's own positions.
- Bots never manage, sell or add to manual positions (see ownership above).
- **Stop audit:** every MA/RSI(2) run first checks that each position it
  owns has a working stop covering the full quantity. Missing → a GTC
  stop is placed at 10% below cost; already below that level → sold. Each
  snapshot also has a "Stop-loss coverage" table that flags any bot
  position as UNPROTECTED. See [protection.py](src/tradingbot/protection.py).
- **No stops on flat positions:** a stop left behind after its shares are
  sold would open a short if triggered. The stop audit skips any stock
  with an exit order already working, and leftover stops are cancelled
  automatically (every step-stop tick and every MA/RSI(2) run). Stops on
  new entries still waiting for the open are left alone.
- **No unintended shorts:** the only negative positions should be the
  iron condor's and ORB credit spreads' sold legs (a credit spread is
  recorded as pending *before* its order is sent, so its short leg is
  never mistaken for a stray). No bot trades a contract another bot
  already holds (IBKR nets positions per contract). Every sell is capped at the quantity IBKR shows
  as held; a partly-filled close books the filled part and retries only
  the remainder (at the bid); the ORB bot buys back any short option on
  its symbols every tick; the snapshot flags any other short in red. See
  [position_guard.py](src/tradingbot/position_guard.py). (2026-09-28: a
  partial-fill retry oversold, leaving short 11 IWM and 2 SPY puts.)
- **Expiry guard (3:57pm):** ORB options have no broker-side stop — the
  bot checks its VWAP exit every ~60s and flattens at 3:55pm. If the bot
  were down at the close, an in-the-money SPY/IWM option would be
  auto-exercised into shares (10 IWM contracts = 1,000 shares, ~$280k).
  `run_expiry_guard` closes any option expiring today, from any strategy,
  at market; it waits out any exit already in progress so it can't
  double-sell. See [run_expiry_guard.py](src/tradingbot/run_expiry_guard.py).
- A daily loss limit per strategy (Rules tab, off until you set it) halts
  that strategy's new entries once today's realized losses reach it.

Run tests with `pytest`.

## Releases and updates

The version is in `pyproject.toml` and shown as a badge in the top right
corner of the Bot controls tab, with a small **Update to vX** button beside
it when a newer release exists (hover: when it last checked). Each release is a `vX.Y.Z` git tag plus a GitHub Release on
**trading-bot-mac** (the repo Mac copies install from), with its notes in
[CHANGELOG.md](CHANGELOG.md). Ordinary commits and pushes don't notify
anyone; only a release does.

**Numbering.** X.Y.Z: Z for fixes, Y for new features, X for a change
people must act on (for example a new required `.env` setting; say so in
the notes).

**Publishing a release (owner).**
1. As you work, add a `- ` line under `## Unreleased` in CHANGELOG.md for
   each change users should know about, written for them. Commit it.
2. Try it, from the Mac repo's folder with any Python 3.11+ (this Windows
   PC works too): `python scripts/release.py 1.3.0 --dry-run`.
3. Publish: `python scripts/release.py 1.3.0`. It shows
   the notes and asks you to type `yes`. Then it sets the version, moves the
   notes under `## 1.3.0 — <date>`, commits only those two files, tags
   `v1.3.0`, pushes master and the tag to trading-bot-mac only, and creates
   the GitHub Release there with `Install-Trading-Bots-mac.zip` attached.

**What an installed copy does** ([updates.py](src/tradingbot/updates.py)):
- Each time the control server starts (8am on weekdays, or from the desktop
  shortcut) it runs `git fetch --tags` against the repo it was cloned from.
  It needs no API key and sends nothing else. It then compares the newest
  `vX.Y.Z` tag with its own version, and saves the result in
  `data/update_status.json`.
- If a newer version exists, the Bot controls tab shows a banner with every
  version's notes since yours, and macOS shows one notification per new
  version.
- **Update now** works only while the bots are idle: not Mon–Fri
  8am–5:15pm New York time, and not while any bot task is running. It runs
  [scripts/update.sh](scripts/update.sh), which:
  - refuses if code files were edited on that Mac;
  - fast-forwards to the tag, reinstalls the packages, checks that the code
    loads, re-registers the launchd jobs and restarts the control server;
  - on any failure, goes back to the previous version;
  - writes the outcome to `data/update_result.json`, which the banner
    shows.

  It never touches `.env`, `data/` or the reports. An open dashboard tab
  reloads itself onto the new version. By hand:
  `bash scripts/update.sh [v1.3.0]`.

Tests: [tests/test_updates.py](tests/test_updates.py).

## Repositories

This is the **Mac** repo, `rshukla29/trading-bot-mac` (public): Mac copies
install and update from it, and `scripts/release.py` publishes its releases
here only, with the installer zip attached. The Windows version lives in
`rshukla29/trading-bot-first` (public) and `rshukla29/trading-bot` (private)
and is never pushed to from here. Strategy fixes are copied over from the
Windows repo (remote `windows`, fetch only) when wanted.

Tests on real Macs: [.github/workflows/macos.yml](.github/workflows/macos.yml)
runs the installer end to end on macOS 15 and the newest macOS at every push (launchd jobs,
a job firing, the wake-up, the Desktop app, an update and a rollback).
