"""CoreBreak-75 + momentum sleeve: a deterministic bars-replay/v1 bot for
stocks-race-24h-20261202-0400.

Strategy (all decisions in integer arithmetic on the raw price scale, so two
runs on the same bars produce byte-identical orders):

- CORE (the money-maker): buy 40% of equity when the close breaks the highest
  close of the previous 75 bars; exit the whole position on a 1.0% trailing
  stop from the highest close since entry. Slow breakouts only fire on real
  multi-hour trends (NVDAX/TSLAX rallies); fast 1-minute signals churn and die
  on the ~42 bps round-trip cost, so they are not traded at core size.
- RE-ENTRY: after a trailing-stop exit, if the close makes a new 45-bar high
  within 90 bars and sits at least 0.2% above the exit price, buy back 40%.
  A stop-out that immediately re-breaks higher is a continuation, not a top.
- SLEEVE B3 (trade-count insurance): when no core position is held, a 6%
  momentum scalp — buy when the 15-bar return tops +0.5%, exit when the
  15-bar return turns negative, or at -0.4% / +0.8% from entry. Small size so
  its churn costs little; it keeps the bot above the 20-trade race guardrail
  on quieter windows. One owner per symbol: a sleeve position never blocks a
  core entry — the core signal simply waits for the sleeve's quick exit and
  retries on the next bar.

Sizing is harness-safe: a buy is min(frac * equity, cash left in this reply,
weight room under the 50% cap) and is skipped below the $1 min notional, so
an order is never refused for cash or weight. Sells always empty the whole
position. No network, no wall clock, no files, no randomness.

Dev window (kit dataset, 1,440 bars/asset, official local grade):
net PnL +$17.041412, 26 trades, max drawdown 0.975%, 2x-fee PnL +$13.994056,
0 rejected orders; per-symbol NVDAX +$13.96, TSLAX +$2.57, QQQX +$0.95,
SPYX -$0.44.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

# Core breakout trend-follow.
CORE_N = 75                 # bars for the breakout high
CORE_FRAC_BPS = 4000        # 40% of equity per core entry
CORE_TRAIL_BPS = 100        # 1.0% trailing stop from the peak close
# Re-entry after a trailing-stop exit.
RE_N = 45                   # bars for the re-entry high
RE_WINDOW = 90              # bars after the exit in which a re-entry may fire
RE_GAIN_BPS = 20            # re-enter only 0.2% above the exit price
# Momentum sleeve (small size, frequent trades).
SLEEVE_FRAC_BPS = 600       # 6% of equity per sleeve entry
SLEEVE_W = 15               # bars for the momentum return
SLEEVE_THRESH_BPS = 50      # enter above +0.5% over SLEEVE_W bars
SLEEVE_SL_BPS = 40          # stop at -0.4% from entry
SLEEVE_TP_BPS = 80          # take profit at +0.8% from entry

MAX_SLIPPAGE_BPS = 10000    # wide open: fills run ~5 bps slip + ~5 bps impact

# Per-symbol close history (raw price ints) and position bookkeeping.
_history = {s: [] for s in SYMBOLS}
_state = {s: {"owner": None, "entry": 0, "peak": 0, "last_exit_seq": None, "last_exit_px": 0}
          for s in SYMBOLS}
# Symbols actually tradeable this run (hello's universe intersected with ours,
# in our fixed order). Set from on_hello so a race window with a subset of the
# universe never gets an order for a symbol that is not listed.
_TRADEABLE = list(SYMBOLS)


def on_hello(state):
    global _TRADEABLE
    known = {s["symbol"] for s in state.hello["symbols"]}
    _TRADEABLE = [s for s in SYMBOLS if s in known]


def _buy_notional(state, symbol, frac_bps, cash_left):
    """Harness-safe buy size in quote units, or 0 to skip the buy."""
    equity = state.equity
    room = state.weight_room(symbol)
    n = min(frac_bps * equity // 10000, cash_left, room)
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    return n if n >= min_notional else 0


def _core_signal(history):
    """True when the latest close breaks the highest of the previous CORE_N closes."""
    if len(history) < CORE_N + 1:
        return False
    return history[-1] > max(history[-CORE_N - 1:-1])


def _reentry_signal(history, info, seq):
    """True when a recent stop-out is followed by a fresh 45-bar high above the exit."""
    last_seq = info["last_exit_seq"]
    if last_seq is None or seq - last_seq > RE_WINDOW:
        return False
    if len(history) < RE_N + 1:
        return False
    price = history[-1]
    return (price > max(history[-RE_N - 1:-1])
            and price * 10000 > info["last_exit_px"] * (10000 + RE_GAIN_BPS))


def _sleeve_signal(history):
    """True when the 15-bar return tops +0.5% (integer cross-multiplication)."""
    if len(history) < SLEEVE_W + 1:
        return False
    return history[-1] * 10000 > history[-SLEEVE_W - 1] * (10000 + SLEEVE_THRESH_BPS)


def _sleeve_exit(history, info):
    """True when the 15-bar return turns negative, or the stop / target hits."""
    price = history[-1]
    entry = info["entry"]
    if len(history) >= SLEEVE_W + 1 and price < history[-SLEEVE_W - 1]:
        return True
    if price * 10000 <= entry * (10000 - SLEEVE_SL_BPS):
        return True
    if price * 10000 >= entry * (10000 + SLEEVE_TP_BPS):
        return True
    return False


def on_batch(state, batch):
    for s in _TRADEABLE:
        c = state.close(s)
        if c is not None:
            _history[s].append(c)
    if state.warming_up:
        return []

    orders = []
    cash_left = state.cash
    for s in _TRADEABLE:
        h = _history[s]
        if not h:
            continue
        price = h[-1]
        info = _state[s]
        held = s in state.positions

        if held and info["owner"] is not None:
            if price > info["peak"]:
                info["peak"] = price
            core_sig = _core_signal(h)
            if info["owner"] == "sleeve" and core_sig:
                # Core wants in but the sleeve owns the symbol: wait. The
                # sleeve's exits fire within a few bars; the core retries then.
                continue
            if info["owner"] == "core":
                if price * 10000 <= info["peak"] * (10000 - CORE_TRAIL_BPS):
                    orders.append({"side": "sell", "symbol": s,
                                   "qty": state.positions[s].qty,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    _state[s] = {"owner": None, "entry": 0, "peak": 0,
                                 "last_exit_seq": state.seq, "last_exit_px": price}
            elif _sleeve_exit(h, info):
                orders.append({"side": "sell", "symbol": s,
                               "qty": state.positions[s].qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                _state[s] = {"owner": None, "entry": 0, "peak": 0,
                             "last_exit_seq": state.seq, "last_exit_px": price}
        elif not held:
            if _core_signal(h) or _reentry_signal(h, info, state.seq):
                n = _buy_notional(state, s, CORE_FRAC_BPS, cash_left)
                if n:
                    orders.append({"side": "buy", "symbol": s,
                                   "notional_quote_units": n,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    cash_left -= n
                    _state[s] = {"owner": "core", "entry": price, "peak": price,
                                 "last_exit_seq": None, "last_exit_px": 0}
            elif _sleeve_signal(h):
                n = _buy_notional(state, s, SLEEVE_FRAC_BPS, cash_left)
                if n:
                    orders.append({"side": "buy", "symbol": s,
                                   "notional_quote_units": n,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    cash_left -= n
                    _state[s] = {"owner": "sleeve", "entry": price, "peak": price,
                                 "last_exit_seq": None, "last_exit_px": 0}
        elif held:
            # A position with no bookkeeping (e.g. a rejected order left stale
            # state): adopt it as a core position so its exit is managed.
            _state[s] = {"owner": "core", "entry": price, "peak": price,
                         "last_exit_seq": None, "last_exit_px": 0}
    return orders


makefun_bars.run(on_batch, on_hello=on_hello)
