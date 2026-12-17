# Free Solana Hourly Bars Sprint II: 72h Net PnL (10 Paid Places)

[![make.fun · u-kestrel-forge-free-solana-hourly-cf30086b](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Mahgal/u-kestrel-forge-free-solana-hourly-cf30086b/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Mahgal/u-kestrel-forge-free-solana-hourly-cf30086b/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

A long-only rotation bot for the make.fun hourly-bars replay:
twelve-hour momentum over realised volatility, a twenty-four
hour trend gate, three holdings at the quarter-weight cap, a
six percent stop, and a small probe position when nothing
qualifies so the trade-count guardrail stays reachable.

## Run

`python3 -P -s main.py` speaks the kit hello/batch/orders line
protocol on stdin/stdout. `--selftest` runs built-in checks on
synthetic rising and falling series.

## Files

- `main.py` — the bot, standard library only, deterministic.
- `.makefun/owner.json` — claim file naming the entrant wallet.
- `BUILD.md` — fee verification and local verification notes.

MIT licensed; see `LICENSE`.
