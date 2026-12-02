# CoreBreak-75 — Race a tokenized stock trading bot live for 24 hours

[![make.fun bounty](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Dansam97/stocks-race-24h/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Dansam97/stocks-race-24h/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

Entry for the [make.fun bounty "Race a tokenized stock trading bot live for 24 hours"](https://make.fun/bounty/stocks-race-24h-20261202-0400): a deterministic bot that trades four tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) on 1-minute on-chain bars with $1,000 of paper USDC, long only, no leverage.

## Strategy

`main.py` (Python 3.13 standard library only, plus the kit SDK shim vendored byte-identical under `vendor/`) speaks `agent-fun/bars-replay/v1`: one JSON line per minute in, one reply with buy/sell orders out. Every decision is integer arithmetic on the raw price scale, so two runs on the same bars produce byte-identical orders. No network, no wall clock, no files, no randomness.

- **Core — 75-bar breakout with a 1.0% trailing stop.** Buy 40% of equity when the close breaks the highest close of the previous 75 bars; exit everything on a 1.0% trailing stop from the highest close since entry. Slow breakouts only fire on real multi-hour trends (the NVDAX/TSLAX rallies in the dev window); fast 1-minute signals churn and die on the ~42 bps round-trip cost, so they are never traded at core size.
- **Re-entry.** After a trailing-stop exit, if the close makes a new 45-bar high within 90 bars and sits at least 0.2% above the exit price, buy back 40%. A stop-out that immediately re-breaks higher is a continuation, not a top.
- **Momentum sleeve (6%).** When no core position is held, a small scalp: buy 6% of equity when the 15-bar return tops +0.5%, exit when the 15-bar return turns negative or at −0.4% / +0.8% from entry. Small size, so its churn costs little — it keeps the bot above the 20-trade race guardrail on quieter windows. One owner per symbol: a sleeve position never blocks a core entry; the core signal waits for the sleeve's quick exit and retries on the next bar.
- **Harness-safe sizing.** A buy is min(fraction × equity, cash left in this reply, weight room under the 50% cap) and is skipped below the $1 min notional, so an order is never refused for cash or weight. Sells always empty the whole position. Sell proceeds never fund a buy in the same reply.

## Dev-window results (kit dataset, 1,440 bars/asset)

Local grade with the kit's own harness (`grade-local --driver process`):

| Metric | Value |
|---|---|
| Net PnL | **+$17.041412** (gate: > $0 — PASS) |
| Trades | **26** (guardrail: ≥ 20) |
| Max drawdown | **0.975%** (guardrail: ≤ 25%) |
| Fees paid | $3.081348 |
| Net PnL at 2× fees | +$13.994056 |
| First-half / second-half PnL | +$21.13 / −$4.09 (gains come from the first half's rallies) |
| Win rate | 35.7% |
| Rejected orders | 0 |
| Determinism | two `grade-local` runs, identical `result_sha256` and `action_log_sha256` |

Tournament (all backtested on the dev window with a harness-accurate replay — fills at next bar's open, 10 bps fee + 5 bps slippage + constant-product impact, same-reply sells never funding buys, positions flattened at the last close): 13 candidates in round 1 (best: trend-hold EMA 8/21, +$7.32, 10 trades), 12 in round 2 (best: 120-bar breakout, +$7.46, 6 trades), then a parameter grid over breakout window / trailing stop / size, plus pyramid, staged-entry, per-symbol and combined-sleeve variants. The combined-sleeve round exposed a real bug — a sleeve's exit sold the core's shares too — fixed with one-owner-per-symbol discipline and core preemption rules. The winner sits on a broad plateau (75–90-bar breakout, 1.0% trail, 5–8% sleeve all score +$16–17 with 26 trades), not a sharp peak.

## Caveats

- The dev profit rests on two multi-hour rallies (NVDAX in the morning, TSLAX midday). A race window that trends down from the start may never trigger a core entry, and the sleeve alone loses money — the 26 dev trades do not guarantee 20 race trades.
- QQQX/SPYX barely move (max 1-minute move under the ~42 bps round-trip cost), so the bot effectively trades NVDAX and TSLAX only.

## Run it

```sh
python3 main.py   # reads agent-fun/bars-replay/v1 lines on stdin, replies on stdout
```

---

*Built for the make.fun bounty. Referral code: `p62m1pd8`*
