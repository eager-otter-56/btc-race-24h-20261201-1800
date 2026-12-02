#!/usr/bin/env python3
"""Trend, with a Dip in Reserve - a regime-switched bot for the
24-hour cbBTC bars race (the improved entry for the 2026-12-01
18:00 UTC run).

What the measurements said
--------------------------
Three frozen dev windows were graded locally with a simulator that
reproduces the official fill model (next-bar open, 4 bps fee, 2 bps
slippage, constant-product impact). Window A, this race's dev
window, rises 2.87 percent in a choppy uptrend. Window B is flat
and choppy, ending where it started. Window C drifts up 2.90
percent. Two earlier bots were measured on all three:

- A pure mean-reversion bot (buy dips under a 240-bar average, sell
  when the dip heals) was positive on every window but earned
  almost nothing in the uptrend: +0.19 on A against +3.55 on B and
  +6.05 on C. In a rising tape it waits for dips that barely come.
- A trend-core bot with an active scalp sleeve earned +15.31 on A
  and +4.78 on C but lost -13.59 on B: the scalp lots, churned by
  an idle governor every twelve quiet bars, bleed fees in a flat
  tape far faster than they earn in a trending one.
- Raising that trend core's target from 70 to 85 percent of equity
  (which incidentally starved the scalp sleeve of cash) earned
  +27.04 on A and +15.54 on C but still lost -2.56 on B, because a
  core built into a flat tape is sold at a small loss when the
  trend line breaks.

Design
------
This bot therefore keeps the two engines that each proved
themselves, gates each one to the regime where it wins, and drops
the scalp churn entirely.

The trend sleeve is the engine. It builds a core position in
130 USDC chunks, spaced at least three bars apart, up to 85
percent of equity, but only in a confirmed uptrend: the close is
above its 90-bar exponential moving average, at least 0.3
percent above its 240-bar average as well, and the trailing
120-bar return is better than +0.5 percent. The trailing-return
threshold matters and was measured, not guessed: at +0.3 percent
this sleeve still fired in the flat window and lost -3.33 there,
while at +0.5 percent the same bot is positive on all three
windows. A flat tape fails at least one of those tests most of
the time, which is the fix for the flat-window loss above. The
trend tranche is sold when the close falls 1.5 percent below the
90-bar average - a break, not a wobble. No new trend chunk is
bought after bar 1200 of the 1440-bar window.

The dip sleeve is the reserve, active only while no trend tranche
is held. It buys 130 USDC chunks up to 85 percent of equity while
the close sits at least 0.4 percent under the 240-bar average, the
trailing 30-bar return is no worse than -0.15 percent (the dip has
stopped falling) and the trailing 60-bar return is no worse than
-1.2 percent (not a crash). It sells the whole dip tranche when
the close heals to 0.3 percent above the average, and bails out
if the close falls 2 percent under the average while the trailing
240-bar return is worse than -2 percent. No dip chunk is bought
after bar 1080.

There is no scalp sleeve and no idle governor. The only extra
trade is insurance: if nothing has filled by bar 480, one 115
USDC lot is bought and managed with a +0.30 percent take-profit,
a -0.60 percent stop and a 60-bar time stop, so the race
guardrail of at least one trade always holds.

Book-keeping
------------
The two tranches share the single position the caps allow, so
every order is tagged by sleeve and the quantity delta reported
by the next batch's account is credited to the sleeve whose order
was pending. The fills of each batch are also scanned: if the
harness rejected the pending order (a slippage cap, a minimum
notional), its tag is cleared at once, because an order that will
never fill must not wedge the book - and a partial sell is never
sent below 115 USDC of value while a tranche remains, the lesson
an earlier race taught when sub-minimum sells were rejected and
the sleeve jammed. A drawdown guard flattens everything and
cools the book for 240 bars when equity falls 5 percent from its
peak. The bot trusts the account in each batch, never its own
order list, reads no clock, no files and no environment, and uses
no randomness, so two runs over the same bars reply byte for
byte identically. It speaks agent-fun/bars-replay/v1 directly:
hello once, then exactly one reply per batch, then done.
"""

import json
import sys

SYMBOL = "CBBTC"
EMA_FAST_SPAN = 90
EMA_SLOW_SPAN = 240
TREND_CHUNK_USDC = 130.0
TREND_TARGET_WEIGHT = 0.85
TREND_GAP_BARS = 3
TREND_TRAIL_MIN = 0.005
TREND_SLOW_MARGIN = 0.003
TREND_BREAK_DROP = 0.015
TREND_LAST_BUILD_BAR = 1200
DIP_CHUNK_USDC = 130.0
DIP_TARGET_WEIGHT = 0.85
DIP_GAP_BARS = 3
DIP_TRIGGER = 0.004
DIP_HEAL = 0.003
DIP_STABLE_FLOOR_30 = -0.0015
DIP_CRASH_FLOOR_60 = -0.012
DIP_BREAKDOWN_DROP = 0.02
DIP_BREAKDOWN_RET_240 = -0.02
DIP_LAST_BUILD_BAR = 1080
CASH_RESERVE_USDC = 115.0
DD_LIMIT = 0.05
COOLDOWN_BARS = 240
INSURANCE_BAR = 480
INSURANCE_USDC = 115.0
INSURANCE_TP = 0.0030
INSURANCE_SL = -0.0060
INSURANCE_MAX_HOLD = 60
MIN_PARTIAL_SELL_USDC = 115.0
MAX_SLIPPAGE_BPS = 300


class TrendWithDip:
    """One instance runs the whole window."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.alpha_fast = 2.0 / (EMA_FAST_SPAN + 1.0)
        self.alpha_slow = 2.0 / (EMA_SLOW_SPAN + 1.0)
        self.order_seq = 0
        self.prev_qty = 0
        self.trend_qty = 0
        self.dip_qty = 0
        self.ins_qty = 0
        self.fill_count = 0
        self.last_trend_bar = -1000
        self.last_dip_bar = -1000
        self.peak_equity = 1000.0
        self.cooldown_until = -1
        self.pending_kind = None
        self.pending_cid = None
        self.pending_price = None
        self.pending_bar = None
        self.ins_entry_price = None
        self.ins_entry_bar = None
        self.ins_done = False
        self.sell_pending = False

    # -- order helpers -------------------------------------------------
    def _next_id(self, tag):
        self.order_seq += 1
        return "%s%d" % (tag, self.order_seq)

    def _buy(self, usdc, kind, close, seq):
        cid = self._next_id("b")
        self.pending_kind = kind
        self.pending_cid = cid
        self.pending_price = close
        self.pending_bar = seq + 1
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": SYMBOL,
            "notional_quote_units": str(int(round(usdc * 1000000.0))),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell(self, qty_raw, kind):
        cid = self._next_id("s")
        self.pending_kind = kind
        self.pending_cid = cid
        self.sell_pending = True
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": SYMBOL,
            "qty": str(qty_raw),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _clear_pending(self):
        self.pending_kind = None
        self.pending_cid = None
        self.pending_price = None
        self.pending_bar = None
        self.sell_pending = False

    # -- market helpers ------------------------------------------------
    def _trailing_return(self, bars_back):
        if len(self.closes) <= bars_back:
            return None
        past = self.closes[-1 - bars_back]
        if past <= 0:
            return None
        return self.closes[-1] / past - 1.0

    # -- main per-batch decision ---------------------------------------
    def on_batch(self, batch):
        seq = batch["seq"]
        account = batch["account"]
        cash = int(account["cash_quote_units"]) / 1000000.0
        equity = int(account["equity_quote_units"]) / 1000000.0
        qty_raw = 0
        for pos in account["positions"]:
            if pos["symbol"] == SYMBOL:
                qty_raw = int(pos["qty"])
        bar = None
        for cand in batch["bars"]:
            if cand["symbol"] == SYMBOL:
                bar = cand
        if bar is None:
            return []
        close = int(bar["c"]) / 100000.0
        self.closes.append(close)
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
        else:
            self.ema_fast += self.alpha_fast * (close - self.ema_fast)
            self.ema_slow += self.alpha_slow * (close - self.ema_slow)

        # A rejected pending order will never fill: clear its tag
        # now, or the book wedges waiting for a fill that is not
        # coming.
        if self.pending_cid is not None:
            for fill in batch.get("fills", []):
                if fill.get("client_id") == self.pending_cid \
                        and fill.get("status") == "rejected":
                    self._clear_pending()
                    break

        # Reconcile fills from the quantity change, credited to the
        # sleeve whose order was pending.
        if qty_raw != self.prev_qty:
            self.fill_count += 1
            delta = qty_raw - self.prev_qty
            kind = self.pending_kind
            if delta > 0:
                if kind == "dip":
                    self.dip_qty += delta
                    self.last_dip_bar = seq
                elif kind == "ins":
                    self.ins_qty += delta
                    self.ins_entry_price = self.pending_price
                    self.ins_entry_bar = self.pending_bar
                else:
                    self.trend_qty += delta
                    self.last_trend_bar = seq
            else:
                if kind == "exit_dip":
                    self.dip_qty = max(0, self.dip_qty + delta)
                elif kind == "exit_ins":
                    self.ins_qty = max(0, self.ins_qty + delta)
                    if self.ins_qty == 0:
                        self.ins_entry_price = None
                        self.ins_entry_bar = None
                elif kind == "exit_trend":
                    self.trend_qty = max(0, self.trend_qty + delta)
                else:
                    self.trend_qty = max(0, self.trend_qty + delta)
                    self.dip_qty = max(0, self.dip_qty + delta)
                    self.ins_qty = max(0, self.ins_qty + delta)
                    if self.ins_qty == 0:
                        self.ins_entry_price = None
                        self.ins_entry_bar = None
            self._clear_pending()
        if qty_raw == 0:
            self.trend_qty = 0
            self.dip_qty = 0
            self.ins_qty = 0
            self.ins_entry_price = None
            self.ins_entry_bar = None
        self.prev_qty = qty_raw

        if equity > self.peak_equity:
            self.peak_equity = equity
        holding = qty_raw > 0

        # Drawdown guard comes first: flatten and cool down.
        if holding and self.peak_equity > 0:
            if equity <= self.peak_equity * (1.0 - DD_LIMIT):
                if not self.sell_pending:
                    self.cooldown_until = seq + COOLDOWN_BARS
                    return [self._sell(qty_raw, "exit_all")]
                return []

        # Insurance lot management.
        if self.ins_qty > 0 and self.ins_entry_price:
            change = close / self.ins_entry_price - 1.0
            held = seq - (self.ins_entry_bar or seq)
            if change >= INSURANCE_TP or change <= INSURANCE_SL \
                    or held >= INSURANCE_MAX_HOLD:
                if not self.sell_pending:
                    return [self._sell(self.ins_qty, "exit_ins")]
            return []

        # Trend exit: the fast trend broke.
        if self.trend_qty > 0 and not self.sell_pending:
            if close < self.ema_fast * (1.0 - TREND_BREAK_DROP):
                return [self._sell(self.trend_qty, "exit_trend")]

        # Dip exits: healed, or the floor gave way.
        if self.dip_qty > 0 and not self.sell_pending:
            if close >= self.ema_slow * (1.0 + DIP_HEAL):
                return [self._sell(self.dip_qty, "exit_dip")]
            ret240 = self._trailing_return(240)
            if close < self.ema_slow * (1.0 - DIP_BREAKDOWN_DROP) \
                    and ret240 is not None \
                    and ret240 < DIP_BREAKDOWN_RET_240:
                return [self._sell(self.dip_qty, "exit_dip")]

        if self.sell_pending or self.pending_kind is not None:
            return []
        if seq <= self.cooldown_until:
            return []
        if len(self.closes) <= EMA_FAST_SPAN:
            # The fast average is still settling; the insurance lot
            # below is the only trade allowed this early, and it has
            # its own bar gate.
            if not (seq >= INSURANCE_BAR and not self.ins_done
                    and self.fill_count == 0 and not holding):
                return []

        # Insurance: bar 480 reached and still no fill at all.
        if seq >= INSURANCE_BAR and not self.ins_done \
                and self.fill_count == 0 and not holding:
            self.ins_done = True
            spend = min(INSURANCE_USDC, cash)
            if spend >= 1.0:
                return [self._buy(spend, "ins", close, seq)]
            return []

        position_value = equity - cash

        # Trend building: only in a confirmed uptrend, and only
        # while no dip tranche is being worked.
        if self.dip_qty == 0 and self.ins_qty == 0 \
                and seq <= TREND_LAST_BUILD_BAR \
                and seq - self.last_trend_bar >= TREND_GAP_BARS \
                and close > self.ema_fast \
                and close > self.ema_slow * (1.0 + TREND_SLOW_MARGIN):
            ret120 = self._trailing_return(120)
            if ret120 is not None and ret120 > TREND_TRAIL_MIN:
                room = TREND_TARGET_WEIGHT * equity - position_value
                spend = min(TREND_CHUNK_USDC, room,
                            cash - CASH_RESERVE_USDC)
                if self.trend_qty == 0 and spend < TREND_CHUNK_USDC:
                    spend = min(TREND_CHUNK_USDC,
                                cash - CASH_RESERVE_USDC)
                if spend >= 1.0 and room > 0:
                    return [self._buy(spend, "trend", close, seq)]

        # Dip building: only while the trend sleeve is flat.
        if self.trend_qty == 0 and self.ins_qty == 0 \
                and seq <= DIP_LAST_BUILD_BAR \
                and seq - self.last_dip_bar >= DIP_GAP_BARS \
                and close <= self.ema_slow * (1.0 - DIP_TRIGGER):
            ret30 = self._trailing_return(30)
            ret60 = self._trailing_return(60)
            if ret30 is not None and ret60 is not None \
                    and ret30 >= DIP_STABLE_FLOOR_30 \
                    and ret60 >= DIP_CRASH_FLOOR_60:
                room = DIP_TARGET_WEIGHT * equity - position_value
                spend = min(DIP_CHUNK_USDC, room,
                            cash - CASH_RESERVE_USDC)
                if spend >= 1.0 and room > 0:
                    return [self._buy(spend, "dip", close, seq)]
        return []


def main():
    bot = TrendWithDip()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            continue
        if kind == "batch":
            orders = bot.on_batch(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
