# Laddered Hold 24h — BTC race bot: $1,000 in 10 x $100 slices, 20 trades, +$37.95 dev PnL

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/yansz54/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/yansz54/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A BTC trading bot for the make.fun 24-hour race (`btc-race-24h-20261201-1800`).
It trades Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute bars, starting
with $1,000 of paper money.

## Strategy

**Laddered Hold 24h**: split the $1,000 into 10 x $100 lots and buy dips and
breakouts in an uptrend, then let winners run with a trailing stop.

- **Entries** — buy a $100 lot when the close dips to SMA(20) − 1.0σ(20), or
  when it breaks the 60-bar high by 5 bps (confirmed 2 bars running). At most
  one buy per 20 bars, no buy within 60 bars of a forced sell-all, and buys
  only while the close sits above SMA(240).
- **Exits** — no take-profit; each lot carries a 1.5% trailing stop from its
  own peak (tightened to 0.8% once the lot has run 3% above its cost) and a
  1.5% hard stop below its cost.
- **Protection** — sell everything when the close sits 0.5% below SMA(60) for
  3 bars running, or when equity falls 1.0% from its peak. After a forced
  sell-all the equity-peak reference restarts and the first re-entry buy must
  be a breakout, not a dip.

## Why it wins

On the dev window the 1-minute noise (σ ≈ 7 bps) is far smaller than a full
round trip (~26 bps in fees, slippage and impact), so frequent trading loses
to fees — the house EMA-cross baseline lost $107 on 72 trades. This bot
trades rarely, buys dips and breakouts in an uptrend, lets winners run, and
caps the downside. It was also stress-tested on synthetic regimes (mirrored
downtrend, reversed window, flat window, block-shuffled windows): worst case
−$11.82 on a −2.8% downtrend window, $0.00 on a flat window.

## Measured results (grade-local, dev window)

- **Net PnL: +$37.95** (+3.80%), 20 trades, fees $0.82, max drawdown 1.12%
- **Net PnL at 2x fees: +$37.12** — the edge is not fee-fragile
- Buy-and-hold on the same window: +$25.26; best house baseline: +$29.67
- Determinism verified: two grade-local runs produce byte-identical action logs

## Run

Standard library only. The kit's Python shim is vendored at
`vendor/makefun_bars.py` (byte-identical to the kit's `sdk/makefun_bars.py`).
The grader runs `python3 -P -s /bot/main.py`.
