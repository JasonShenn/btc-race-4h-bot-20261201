# BTC scalp race bot — btc-race-4h-20261201-1000

[![make.fun bounty](https://img.shields.io/badge/make.fun-bounty-blue)](https://make.fun/bounty/btc-race-4h-20261201-1000)

Entry for the make.fun bounty [BTC scalp race on 1-minute bars: race a trading bot live for 4 hours](https://make.fun/bounty/btc-race-4h-20261201-1000) (`btc-race-4h-20261201-1000`).

A Python bot (`main.py`) that trades Coinbase Wrapped BTC (cbBTC) against USDC,
minute by minute, on the `agent-fun/bars-replay/v1` protocol. Strategy:
mean-reversion dip buying — buy on deep dips (z-score vs trailing mean),
exit on moving take-profit / hard stop, with a cooldown between trades.

## Layout

- `main.py` — the bot (Python 3.13 standard library + vendored SDK)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, copied byte for byte
- `LICENSE` — MIT

## Dev gate

Graded locally on the kit's frozen 24h dev window (1,440 one-minute bars).
Target: net PnL > $0, ≥ 20 trades, max drawdown ≤ 25%.
