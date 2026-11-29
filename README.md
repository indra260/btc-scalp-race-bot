# btc-scalp-race-bot

[![BTC scalp race](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![Rank](https://make.fun/badge/btc-race-4h-20261129-1500/indra260/btc-scalp-race-bot/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![Reward](https://make.fun/badge/btc-race-4h-20261129-1500/indra260/btc-scalp-race-bot/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)

A 1-minute cbBTC scalper for the [BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500) on make.fun. Paper money only — nothing here trades for real.

## Strategy

Long only, one position, $1,000 starting capital. Two legs share the slot:

- **Trend** (the profit engine): enter when EMA(8) crosses above EMA(21) *and*
  the last 5 bars already rose ≥ 15 bps — the cross alone fires on noise, the
  momentum filter keeps only crosses that arrive with the market moving.
  Size 60% of equity. Exit on +150 bps, −50 bps, the EMAs crossing back down,
  or 60 bars held.
- **Scalp** (the trade-count filler): enter on a 5-bar dip of ≥ 10 bps —
  1-minute cbBTC mean-reverts after sharp drops. Size 12% of equity (≥ $100
  minimum), so a round trip costs only ~15 bps in fees, slippage and impact.
  Exit on +30 bps, −60 bps, or 15 bars held.

A trend signal always wins the slot: if it fires while a scalp is held, the
bot sells the scalp and buys the trend in the same reply. After any exit it
waits 2 bars before re-entering.

Costs matter more than signals here: a full-size round trip pays ~26 bps
while 1-minute bars only move ~6 bps (1σ), so the bot trades small and
patiently, never chases a single bar, and never holds through a reversal.

## Run it

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

Standard library only. No network, no wall clock, no files outside the repo —
every decision is a pure function of the bars seen so far, so two runs on
the same data produce identical orders.

## Grade it locally

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

## License

MIT — see [LICENSE](LICENSE).
