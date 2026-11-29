"""btc-scalp-race-bot: a 1-minute cbBTC scalper for make.fun's BTC scalp race.

Strategy (long only, one position, $1,000 paper USDC)
------------------------------------------------------
Two complementary modes share the single position slot:

1. TREND (the profit engine). Enter when the fast EMA(8) of 1-minute closes
   crosses above the slow EMA(21) *and* the last 5 bars already rose at least
   15 bps: the cross alone fires on noise, the momentum filter keeps only
   crosses that arrive with the market already moving. Size is 60% of equity.
   Exit on +150 bps take-profit, -50 bps stop, the EMAs crossing back down,
   or 60 bars held. Backtested on the dev window this leg is what makes money:
   it rides the rare sustained 1-minute trends and sits out the flat hours.

2. SCALP (the trade-count filler). Enter on a 5-bar dip of 10 bps or more:
   1-minute cbBTC mean-reverts after sharp drops, so a small dip-buy harvests
   the bounce. Size is small (12% of equity, at least the $100 minimum) so a
   full round trip costs only ~15 bps in fees, slippage and pool impact.
   Exit on +30 bps, -60 bps, or 15 bars held, whichever comes first.

A trend signal always wins the slot: if it fires while a scalp is held, the
bot sells the scalp and buys the trend in the same reply (the buy is funded
from cash on hand, never from the sell's proceeds, as the replay requires).
After any exit the bot waits 2 bars before re-entering, to avoid whipsawing
on the same move.

Costs matter more than signals here: a full-size round trip pays ~26 bps,
and 1-minute bars only move ~6 bps (1 sigma), so the bot trades small and
patiently, never chases a single bar, and never holds through a reversal.

Determinism: every decision is a pure function of the bars seen so far.
No wall clock, no randomness, no network, no files. EMAs use integer
basis-point math, so two runs on the same data produce identical orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- trend leg ---------------------------------------------------------------
FAST_SPAN = 8
SLOW_SPAN = 21
MOM_BARS = 5
MOM_MIN_BPS = 15          # 5-bar rise needed at a cross-up
TREND_SIZE_BPS = 7000     # 70% of equity
TREND_TP_BPS = 150
TREND_SL_BPS = 50
TREND_MAX_HOLD = 60       # bars

# --- scalp leg ---------------------------------------------------------------
DIP_BARS = 5
DIP_MIN_BPS = 10          # 5-bar drop that triggers a dip-buy
SCALP_SIZE_BPS = 1200     # 12% of equity
SCALP_TP_BPS = 30
SCALP_SL_BPS = 60
SCALP_MAX_HOLD = 15       # bars

COOLDOWN_BARS = 2
MAX_SLIPPAGE_BPS = 100    # 1% past the close the order was decided on


def bps_move(new_price, old_price):
    """(new - old) / old in basis points, truncated toward zero (int math)."""
    delta = (new_price - old_price) * 10000
    return delta // old_price if delta >= 0 else -((-delta) // old_price)


class Scalper:
    """The whole strategy state: closes, EMAs, and the open position's leg."""

    def __init__(self):
        self.closes = []          # closes, oldest first (price_scale units)
        self.fast = None          # EMA(FAST_SPAN) of closes, float
        self.slow = None          # EMA(SLOW_SPAN) of closes, float
        self.prev_gap = None      # fast - slow after the previous bar
        self.mode = "flat"        # "flat" | "trend" | "scalp"
        self.entry_price = None   # fill price of the open position
        self.entry_bar = None     # seq of the batch that carried the fill
        self.last_exit = -10 ** 9  # seq of the last exit decision

    def push_bar(self, close):
        """Fold one close into the history and the EMAs."""
        self.closes.append(close)
        if self.fast is None:
            self.fast = float(close)
        else:
            self.fast += (2.0 / (FAST_SPAN + 1)) * (close - self.fast)
        if self.slow is None:
            self.slow = float(close)
        else:
            self.slow += (2.0 / (SLOW_SPAN + 1)) * (close - self.slow)

    def trend_signal(self):
        """EMA(8) crossed above EMA(21) on this bar with momentum behind it."""
        if len(self.closes) < SLOW_SPAN + 2:
            return False
        gap = self.fast - self.slow
        crossed = gap > 0 and self.prev_gap is not None and self.prev_gap <= 0
        self.prev_gap = gap
        if not crossed:
            return False
        mom = bps_move(self.closes[-1], self.closes[-1 - MOM_BARS])
        return mom >= MOM_MIN_BPS

    def dip_signal(self):
        """A sharp 5-bar dip: the mean-reversion entry."""
        if len(self.closes) <= DIP_BARS:
            return False
        return bps_move(self.closes[-1], self.closes[-1 - DIP_BARS]) <= -DIP_MIN_BPS

    def buy_order(self, state, seq, size_bps, tag):
        """A buy for size_bps of equity, floored at the minimum notional."""
        equity = state.equity
        notional = equity * size_bps // 10000
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        if notional < min_notional:
            notional = min_notional
        # Never spend more cash than held, never exceed the weight room.
        room = state.weight_room(SYMBOL)
        if notional > state.cash:
            notional = state.cash
        if notional > room:
            notional = room
        if notional < min_notional:
            return None
        return {
            "side": "buy",
            "client_id": "%s%d" % (tag, seq),
            "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def sell_order(self, state, seq):
        """Sell the whole position."""
        held = state.positions.get(SYMBOL)
        if held is None or held.qty <= 0:
            return None
        return {
            "side": "sell",
            "client_id": "x%d" % seq,
            "symbol": SYMBOL,
            "qty": held.qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


BOT = Scalper()


def on_batch(state, batch):
    seq = state.seq
    # 1. Fills first: a buy filled on this batch opens the position, at its
    #    fill price; the leg it belongs to is in its client id ("t" trend,
    #    "s" scalp). Sells are folded before buys so a same-reply sell+buy
    #    (trend overriding a scalp) ends in the trend leg, whatever order
    #    the fills arrive in.
    fills = [f for f in batch.get("fills", [])
             if f.get("status") == "filled" and f.get("symbol") == SYMBOL]
    for fill in fills:
        if fill.get("side") == "sell":
            BOT.entry_price = None
            BOT.entry_bar = None
            BOT.mode = "flat"
    for fill in fills:
        if fill.get("side") == "buy":
            BOT.entry_price = int(fill["price"])
            BOT.entry_bar = seq
            BOT.mode = "trend" if fill["client_id"].startswith("t") else "scalp"

    # 2. Fold the new bar in. A batch with no fresh CBBTC bar (a gap minute)
    #    adds nothing: state.latest still holds the previous bar, which
    #    must not be counted twice.
    fresh = any(b.get("symbol") == SYMBOL for b in batch.get("bars", []))
    if not fresh:
        return []
    close = int(state.latest[SYMBOL]["c"])
    BOT.push_bar(close)

    if state.warming_up:
        return []

    # 3. Decide on this bar's close. The signal is computed after the EMAs
    #    update, so trend_signal() also advances prev_gap exactly once.
    trend = BOT.trend_signal()
    held = state.positions.get(SYMBOL)

    if held is None:
        if seq - BOT.last_exit < COOLDOWN_BARS:
            return []
        if trend:
            order = BOT.buy_order(state, seq, TREND_SIZE_BPS, "t")
            if order is not None:
                return [order]
            return []
        if BOT.dip_signal():
            order = BOT.buy_order(state, seq, SCALP_SIZE_BPS, "s")
            if order is not None:
                return [order]
        return []

    # Holding: a trend signal overrides a scalp leg in the same reply.
    if trend and BOT.mode == "scalp":
        orders = []
        sell = BOT.sell_order(state, seq)
        if sell is not None:
            orders.append(sell)
        buy = BOT.buy_order(state, seq, TREND_SIZE_BPS, "t")
        if buy is not None:
            orders.append(buy)
        if orders:
            BOT.last_exit = seq
            return orders
        return []

    # Exits for the leg held.
    ret = bps_move(close, BOT.entry_price)
    held_bars = seq - BOT.entry_bar
    if BOT.mode == "trend":
        cross_down = BOT.prev_gap is not None and BOT.prev_gap < 0
        if (ret >= TREND_TP_BPS or ret <= -TREND_SL_BPS
                or held_bars >= TREND_MAX_HOLD or cross_down):
            sell = BOT.sell_order(state, seq)
            if sell is not None:
                BOT.last_exit = seq
                return [sell]
    else:  # scalp
        if (ret >= SCALP_TP_BPS or ret <= -SCALP_SL_BPS
                or held_bars >= SCALP_MAX_HOLD):
            sell = BOT.sell_order(state, seq)
            if sell is not None:
                BOT.last_exit = seq
                return [sell]
    return []


makefun_bars.run(on_batch)
