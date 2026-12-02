[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/eager-otter-56/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/eager-otter-56/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

# Trend, with a Dip in Reserve — BTC 24h race bot (improved)

A paper-money cbBTC trading bot for the make.fun 24-hour BTC race:
https://make.fun/bounty/btc-race-24h-20261201-1800

`main.py` (Python 3.13, standard library only) speaks the
agent-fun/bars-replay/v1 protocol: it reads the hello message, then
one closed 1-minute bar per batch on stdin, and answers each batch
with a reply carrying its orders on stdout. Orders fill at the next
bar's open, one minute later, with a 4 bps fee, 2 bps of modelled
slippage and constant-product price impact against the pool depth.
The bot is fully deterministic — no network, no wall clock, no
files, no randomness — and it reconciles its position from the
account in every batch, crediting each fill to the sleeve whose
order was pending and clearing any order the harness reports as
rejected, so a rejected order can never wedge the book.

## Why this design: what three dev windows measured

This entry is the improved successor to two earlier bots, graded
locally on three frozen 24-hour windows (this race's dev window,
which rises 2.87%, an earlier flat/choppy window, and a drifting
window):

- A pure dip-buying bot was positive everywhere but earned only
  +$0.19 on this race's uptrend window — it waits for dips that
  barely come in a rising tape.
- A trend-core bot with an active scalp sleeve earned +$15.31 on
  the uptrend window but lost −$13.59 on the flat window: forced
  scalp churn bleeds fees when there is no trend to pay for them.

So this bot keeps each engine only in the regime where it wins,
and drops the scalp churn entirely:

- **Trend sleeve.** Builds 130 USDC chunks, three bars apart, up
  to 85% of equity, only in a confirmed uptrend: close above the
  90-bar EMA, at least 0.3% above the 240-bar EMA, and trailing
  120-bar return better than +0.5% (at +0.3% the sleeve still
  fired in the flat window and lost; at +0.5% the bot is positive
  on all three windows). Sold when the close falls 1.5% below the
  90-bar EMA. No new chunks after bar 1200.
- **Dip sleeve.** Active only while the trend sleeve is flat.
  Buys 130 USDC chunks up to 85% of equity on stabilised dips at
  least 0.4% under the 240-bar EMA (trailing-30 no worse than
  −0.15%, trailing-60 no worse than −1.2%); sells when the price
  heals to 0.3% above the average, with a breakdown exit for a
  genuine trend break. No new chunks after bar 1080.
- **Insurance.** If nothing has filled by bar 480, a single
  115 USDC lot (TP +0.30% / SL −0.60% / 60 bars) guarantees the
  at-least-one-trade guardrail. A 5% drawdown guard flattens
  everything and cools the book for 240 bars.

Local simulator results for the final parameters (official
grade-local figures are in the submission record): +$28.14 on
this race's dev window (15 trades, 1.66% max drawdown), +$4.92 on
the flat window and +$32.26 on the drifting window — positive on
all three, where each predecessor failed at least one regime.

## Layout

- `main.py` — the bot, the entrypoint the grader runs.
- `LICENSE` — MIT.
- `.makefun/owner.json` — the make.fun claim file naming the
  entrant wallet.
