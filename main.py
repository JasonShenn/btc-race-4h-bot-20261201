"""BTC scalp bot for btc-race-4h-20261201-1000 (agent-fun/bars-replay/v1).

Strategy: tranche mean-reversion scalper on 1-minute cbBTC bars.
  - Every close is scored against the trailing 20-bar mean and standard
    deviation of closes: z = (close - mean) / sd, in integer basis points.
  - While z is below -0.1 the bot buys one fixed $100 tranche per bar
    (the smallest allowed buy), up to 100% of equity. The bar is shallow
    on purpose: the close only has to sit a tenth of a standard
    deviation under its trailing 20-bar mean. Buying small and often
    spreads the entry across the dip instead of catching one falling
    knife, and keeps the price impact of each fill near 1 bp.
  - The position is sold in rungs against its average cost (fees
    included): 25% of the quantity at +25 bps, another 25% at +50 bps,
    the rest at +75 bps. A hard stop sells everything at -150 bps, and
    a position held 180 bars is closed. After a full exit the bot rests
    2 bars before it may buy again.
  - One order per reply at most, so the pool a fill walks is untouched.

Determinism: no wall clock, no environment, no randomness. The only
state is the list of closes and a few counters, all derived from the
bars the harness sends. The seed from hello is accepted and ignored:
the bot needs no randomness. Float arithmetic (mean / sd) follows the
same operation order on every run, so two executions agree exactly.

Units (from hello): quote USDC scale 6, price scale 5, qty scale 8.
A quote amount of 100_000_000 units is $100. Prices arrive as integer
strings at price scale 5; value(qty, price) = qty * price * 10^6
// 10^(8 + 5) quote units.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- tuned parameters (dev window: 1440 bars) ---------------------------
WINDOW = 20              # trailing bars for the mean / sd of closes
Z_ENTRY_BPS = -1000      # buy a tranche while z < -0.1
TRANCHE_UNITS = 100_000_000   # $100 per buy, the minimum notional
BUY_COOLDOWN_BARS = 1    # bars between two tranche buys
# (pnl bps vs average cost, fraction of the current quantity in bps)
SELL_LADDER = ((25, 2500), (50, 2500), (75, 10000))
STOP_BPS = 150           # hard stop, sell everything
MAX_HOLD_BARS = 180      # close a stale position
EXIT_COOLDOWN_BARS = 2   # rest after a full exit
MAX_SLIPPAGE_BPS = 150   # vs the latest close at decision time


def _mean_sd(closes):
    """Mean and standard deviation of the last WINDOW closes (floats,
    exactly as the local backtester computes them)."""
    window = closes[-WINDOW:]
    n = len(window)
    mean = sum(window) / n
    var = sum((c - mean) * (c - mean) for c in window) / n
    return mean, math.sqrt(var)


class Bot:
    def __init__(self, hello):
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = []          # closes of CBBTC, oldest first
        self.held_bars = 0        # bars since the current position opened
        self.sell_rung = 0        # next rung of SELL_LADDER to trigger
        self.since_buy = 10 ** 9  # bars since the last tranche buy
        self.cool = 0             # bars left of the post-exit rest

    def _avg_price(self, state):
        """Average cost price of the held quantity, price-scale units."""
        holding = state.positions.get(SYMBOL)
        if holding is None or holding.qty <= 0:
            return None
        # cost (quote units) -> price: price = cost * 10^13 / (qty * 10^6)
        return holding.cost * 10 ** 13 // (holding.qty * 10 ** 6)

    def _position_value(self, state, close):
        holding = state.positions.get(SYMBOL)
        if holding is None or holding.qty <= 0:
            return 0
        return state.value(SYMBOL, holding.qty, close)

    def on_batch(self, state, batch):
        if self.cool > 0:
            self.cool -= 1
        self.since_buy += 1
        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYMBOL:
                bar = b
                break
        if bar is None:
            # No CBBTC bar this minute: nothing to decide on.
            return []
        close = int(bar["c"])
        self.closes.append(close)
        if len(self.closes) < WINDOW or state.warming_up:
            return []
        mean, sd = _mean_sd(self.closes)
        if sd == 0:
            return []
        # z in bps, floored; negative when the close is below the mean.
        z_bps = (close - mean) * 10000 // sd
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0

        if qty > 0:
            self.held_bars += 1
            avg_px = self._avg_price(state)
            pnl_bps = (close - avg_px) * 10000 // avg_px
            # Full exits first: hard stop, stale position.
            if pnl_bps <= -STOP_BPS or self.held_bars >= MAX_HOLD_BARS:
                self._reset_position()
                self.cool = EXIT_COOLDOWN_BARS
                return [self._sell(qty)]
            # Sell rungs, in order, against the average cost.
            if self.sell_rung < len(SELL_LADDER):
                threshold, frac_bps = SELL_LADDER[self.sell_rung]
                if pnl_bps >= threshold:
                    sell_qty = qty if frac_bps >= 10000 else qty * frac_bps // 10000
                    if sell_qty <= 0:
                        sell_qty = qty
                    if sell_qty < qty and state.value(SYMBOL, sell_qty, close) < self.min_notional:
                        # A partial sell below the minimum must close all.
                        sell_qty = qty
                    self.sell_rung += 1
                    if sell_qty >= qty:
                        self._reset_position()
                        self.cool = EXIT_COOLDOWN_BARS
                    return [self._sell(sell_qty)]
            # Top up: another tranche while the dip lasts.
            if (z_bps < Z_ENTRY_BPS and self.since_buy >= BUY_COOLDOWN_BARS
                    and state.cash >= self.min_notional):
                room = state.equity - self._position_value(state, close)
                amount = TRANCHE_UNITS
                if amount > state.cash:
                    amount = state.cash
                if amount > room:
                    amount = room
                if amount >= self.min_notional:
                    self.since_buy = 0
                    return [self._buy(amount)]
            return []

        # Flat: start a position on a dip, after the post-exit rest.
        if self.cool > 0:
            return []
        if z_bps < Z_ENTRY_BPS and state.cash >= self.min_notional:
            amount = TRANCHE_UNITS
            if amount > state.cash:
                amount = state.cash
            if amount >= self.min_notional:
                self.held_bars = 0
                self.sell_rung = 0
                self.since_buy = 0
                return [self._buy(amount)]
        return []

    def _reset_position(self):
        self.held_bars = 0
        self.sell_rung = 0

    def _buy(self, amount):
        return {"side": "buy", "symbol": SYMBOL,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell(self, qty):
        return {"side": "sell", "symbol": SYMBOL, "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}


def main():
    bot = None

    def on_hello(state):
        nonlocal bot
        bot = Bot(state.hello)

    def on_batch(state, batch):
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
