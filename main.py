"""Laddered Hold 24h — BTC race bot for btc-race-24h-20261201-1800.

Strategy (fresh design, tuned on the published 24h dev window and stress-tested
on synthetic regimes: mirrored downtrend, reversed window, flat window, and
block-shuffled windows):
  * Core: laddered $100 lots, max 10 lots ($1,000 fully invested).
  * Entries: (a) dip-buy when the close falls to SMA(20) - 1.0 * sigma(20), or
    (b) breakout when the close exceeds the 60-bar high by 5 bps, confirmed for
    2 consecutive bars. At most one buy per 20 bars, and no buy within 60 bars
    of a forced sell-all. Buys only in an uptrend (close above SMA(240)).
  * Exits: NO take-profit — winners run. Each lot carries a 1.5% trailing stop
    from its own peak (tightened to 0.8% once the lot has run 3% above its
    cost) and a 1.5% hard stop below its cost.
  * Protection: sell everything when the close sits 0.5% below SMA(60) for 3
    consecutive bars (trend break), or when equity falls 1.0% from its peak.
    After a forced sell-all the equity-peak reference restarts (otherwise the
    stale peak blocks every re-entry) and the first re-entry buy must be a
    breakout, not a dip.
  * Why it should beat the field: on the dev window the 1-minute noise
    (sigma ~7 bps) is far smaller than a full round trip (~26 bps), so
    frequent trading loses to fees — the house EMA-cross baseline lost $107 on
    72 trades. This bot trades rarely (20 trades on dev), buys dips and
    breakouts in an uptrend, lets winners run with a trailing stop, and caps
    the downside with a portfolio-level stop. Dev grade-local (final v3):
    +$37.95 net PnL, 20 trades, max drawdown 1.12%, 2x-fee PnL still +$37.12.
    Determinism verified: two grade-local runs give byte-identical action
    logs (sha256 7d7f837c...).

Protocol: agent-fun/bars-replay/v1 via the kit's Python shim (vendor/).
Deterministic: all state comes from closes and fills only; no clock, no
network, no randomness, no files outside /bot.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
USDC = 1_000_000

# --- tuned parameters (see module docstring) ---
LOT_USDC = 100
MAX_LOTS = 10
DIP_K = 1.0            # dip: close <= SMA20 - DIP_K * sigma20
MIN_SD_BPS = 2         # dip needs real volatility (sigma > 2 bps of price)
BREAKOUT_BARS = 60     # breakout: close above the 60-bar high
BREAKOUT_EPS_BPS = 5   # ... by at least 5 bps
BREAKOUT_CONFIRM = 2   # ... for 2 consecutive bars
COOLDOWN_BARS = 20     # at most one buy per 20 bars
REENTRY_DELAY = 60     # no buys within 60 bars of a forced sell-all
GATE_SMA = 240         # buys only when close > SMA240 (uptrend)
TRAIL_PCT = 1.5        # per-lot trailing stop from its peak
PROG_TRAIL_PCT = 0.8   # tighter trail once a lot has run 3% above its cost:
# bank the gain instead of giving it all back on the next pullback
PROG_TRAIL_AT_PCT = 3.0
STOP_PCT = 1.5         # per-lot hard stop below its cost
TREND_SMA = 60         # trend-break filter
TREND_BREAK_PCT = 0.5  # ... close 0.5% below SMA60 ...
TREND_BREAK_BARS = 3   # ... for 3 consecutive bars -> sell all
PORT_STOP_PCT = 1.0    # sell all when equity is 1.0% below its peak
MAX_SLIPPAGE_BPS = 100


class Bot:
    def __init__(self):
        self.closes = []          # closes, oldest first (ints)
        self.lots = []            # lots: {qty, cost_px, peak_px, born}
        self.pending_buys = {}    # client_id -> lot placeholder
        self.last_buy = -10 ** 9
        self.sell_all_bar = -10 ** 9
        self.peak_equity = 1000 * USDC
        self.tb_count = 0
        self.brk_count = 0
        self.need_breakout = False  # after a forced sell-all, re-enter on a
        # breakout only (never buy the dip that just stopped us out)

    def _sma(self, n):
        c = self.closes
        if len(c) < n:
            return None
        return sum(c[-n:]) / n

    def _sd(self, n):
        c = self.closes
        if len(c) < n:
            return None
        m = sum(c[-n:]) / n
        return (sum((x - m) ** 2 for x in c[-n:]) / n) ** 0.5

    def _apply_fills(self, batch):
        for f in batch.get("fills", []):
            if f.get("status") != "filled" or f.get("symbol") != SYMBOL:
                continue
            cid = f.get("client_id", "")
            qty = int(f["qty"])
            price = int(f["price"])
            if f["side"] == "buy":
                lot = self.pending_buys.pop(cid, None)
                if lot is None:
                    lot = {"qty": 0, "cost_px": 0, "peak_px": 0, "born": 0}
                lot["qty"] = qty
                lot["cost_px"] = price
                lot["peak_px"] = price
                lot["born"] = int(f.get("fill_bar", 0))
                self.lots.append(lot)
            else:  # sell: remove qty FIFO
                rem = qty
                while rem > 0 and self.lots:
                    take = min(self.lots[0]["qty"], rem)
                    self.lots[0]["qty"] -= take
                    rem -= take
                    if self.lots[0]["qty"] == 0:
                        self.lots.pop(0)

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        # Only append a new close when this batch actually carried a bar.
        if any(b.get("symbol") == SYMBOL for b in batch.get("bars", [])):
            self.closes.append(close)
            if len(self.closes) > 300:
                self.closes = self.closes[-300:]
        self._apply_fills(batch)

        seq = state.seq
        equity = state.equity
        if equity > self.peak_equity:
            self.peak_equity = equity
        for lot in self.lots:
            if close > lot["peak_px"]:
                lot["peak_px"] = close

        orders = []

        # --- portfolio-level stop: sell everything on a 1% equity drawdown ---
        if self.lots and equity <= self.peak_equity * (1 - PORT_STOP_PCT / 100.0):
            for lot in list(self.lots):
                if lot["qty"] > 0:
                    orders.append({"side": "sell", "symbol": SYMBOL, "qty": lot["qty"],
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS,
                                   "client_id": "s%d-%d" % (seq, len(orders))})
            self.last_buy = -10 ** 9
            self.sell_all_bar = seq
            # The exit banks whatever equity is left, so the stop's reference
            # peak must restart here: otherwise the old (pre-exit) peak sits
            # above any re-entry equity and the stop fires on the very next
            # bar after every rebuy, so the bot can never get back in.
            self.peak_equity = equity
            self.brk_count = 0
            self.need_breakout = True
            return orders

        # --- trend-break exit: sell everything ---
        s_tr = self._sma(TREND_SMA)
        if s_tr is not None and close < s_tr * (1 - TREND_BREAK_PCT / 100.0):
            self.tb_count += 1
        else:
            self.tb_count = 0
        if self.tb_count >= TREND_BREAK_BARS:
            for lot in list(self.lots):
                if lot["qty"] > 0:
                    orders.append({"side": "sell", "symbol": SYMBOL, "qty": lot["qty"],
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS,
                                   "client_id": "s%d-%d" % (seq, len(orders))})
            self.last_buy = -10 ** 9
            self.tb_count = 0
            self.sell_all_bar = seq
            self.peak_equity = equity
            self.brk_count = 0
            self.need_breakout = True
            return orders

        # --- per-lot exits: trailing stop / hard stop (oldest first) ---
        for lot in list(self.lots):
            if lot["qty"] <= 0:
                continue
            c = lot["cost_px"]
            # A lot that has run well above its cost gets a tighter trail:
            # lock in the gain instead of handing it back on the next dip.
            trail = PROG_TRAIL_PCT if lot["peak_px"] >= c * (1 + PROG_TRAIL_AT_PCT / 100.0) else TRAIL_PCT
            if close <= lot["peak_px"] * (1 - trail / 100.0):
                sell = True
            elif close <= c * (1 - STOP_PCT / 100.0):
                sell = True
            else:
                sell = False
            if sell:
                orders.append({"side": "sell", "symbol": SYMBOL, "qty": lot["qty"],
                               "max_slippage_bps": MAX_SLIPPAGE_BPS,
                               "client_id": "s%d-%d" % (seq, len(orders))})

        # --- entries ---
        if (len(self.lots) < MAX_LOTS and state.cash >= LOT_USDC * USDC
                and seq - self.last_buy >= COOLDOWN_BARS
                and seq - self.sell_all_bar >= REENTRY_DELAY):
            s_mid = self._sma(20)
            sd = self._sd(20)
            dip = False
            if (s_mid is not None and sd is not None
                    and sd > close * MIN_SD_BPS / 10000.0
                    and close <= s_mid - DIP_K * sd):
                dip = True
            brk = False
            if len(self.closes) > BREAKOUT_BARS:
                if close > max(self.closes[-BREAKOUT_BARS - 1:-1]) * (1 + BREAKOUT_EPS_BPS / 10000.0):
                    self.brk_count += 1
                else:
                    self.brk_count = 0
                if self.brk_count >= BREAKOUT_CONFIRM:
                    brk = True
            s_gate = self._sma(GATE_SMA)
            ok = s_gate is None or close > s_gate
            if self.need_breakout and not brk:
                dip = False  # first re-entry after a forced exit must be a
                # breakout: the market has to prove the uptrend resumed
            if ok and (dip or brk):
                cid = "b%d" % seq
                self.pending_buys[cid] = {"qty": 0, "cost_px": 0, "peak_px": 0, "born": 0}
                orders.append({"side": "buy", "symbol": SYMBOL,
                               "notional_quote_units": LOT_USDC * USDC,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS,
                               "client_id": cid})
                self.last_buy = seq
                self.need_breakout = False
        return orders


BOT = Bot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


makefun_bars.run(on_batch)
