# Adversarial Market-Making Agent

[![one-command run](https://github.com/KarunyaaLN/yubi-challenge/actions/workflows/one-command-run.yml/badge.svg)](https://github.com/KarunyaaLN/yubi-challenge/actions/workflows/one-command-run.yml)

Yubi Engineering Campus Challenge, Problem 3. A market maker that quotes a bid and an ask,
skews against its inventory, estimates how toxic the order flow is, and cannot breach its
risk limits whatever the strategy asks for. It ships with its own exchange simulator,
adversarial traders, benchmark harness and tournament mode.

## Results at a glance

20 unseen seeds × 6 market regimes, 60 s each; PnL in ticks marked to the true value. Full
numbers and interactive charts: `out/report.html`. To watch the agent trade, open `out/replay.html`:
pick a market regime, press play, and see quotes, fills, inventory and toxicity move (both pages
are single offline files, also attached to every CI run as `benchmark-report`).

| Strategy | Solo PnL | Solo max drawdown | Peak inventory | Shared-book tournament PnL (95% CI) |
|---|---|---|---|---|
| **Ours: GLFT + toxicity** | 960 | **181** | **21** | **−114** (−209 to −19) |
| GLFT without toxicity | 969 | 230 | 24 | −186 (−333 to −39) |
| Penny jumper | 885 | 466 | 43 | −381 (−538 to −225) |
| Fixed spread | 849 | 472 | 42 | −431 (−769 to −94) |

- Under half the drawdown and inventory of the simple bots; first in the shared-book tournament.
- Risk invariants hold in every test, including random hostile action sequences (114 tests).
- Honest limits: simple bots earn more alone in calm, toxic and flash-crash markets, and the
  toxicity layer's average gain against rivals (+69 ticks) is not significant on unseen seeds;
  it mainly cuts tail losses (worst-5% −1,585 vs −2,288). See `SUBMISSION.md`.

## Run it (one command)

```bash
make run
```

Without `make` (for example Windows PowerShell):

```bash
docker build -t yubi-mm . && docker run --rm -v "${PWD}/out:/app/out" yubi-mm
```

This builds the image, runs the test suite, then a benchmark sized to the remaining time budget,
and writes `out/report.html`, `out/replay.html` and `out/metrics.json`. CI runs this exact command on a clean
Ubuntu runner on every push: build plus run took 125 s (limit 180 s).

## Run it locally (Python 3.11 or 3.12)

```bash
pip install --require-hashes -r requirements.lock
pytest -q
```

```bash
PYTHONPATH=src python -m mm run --scenario configs/toxic.toml --strategy glft_tox
PYTHONPATH=src python -m mm tournament --seeds 10
PYTHONPATH=src python -m mm bench --seeds 20 --duration 60
```

In PowerShell set `$env:PYTHONPATH = "src"` first.

## Execution flow

```
 true value (jump-diffusion, regime drawn per seed)
        |
 background traders: noise, informed, momentum, latency sniper, passive depth
        | orders (each with its own latency)
        v
 Exchange: price-time order book, self-trade prevention, fees  --> integer ledger
        ^                                  | events
        |                                  v
   Risk gate  <-- actions --  Strategy  <-- SimAdapter (market view without own orders)
```

| Path | Contents |
|---|---|
| `src/mm/exchange`, `sim`, `accounting` | order book, matching engine, event clock, ledger |
| `src/mm/market` | value process and background traders |
| `src/mm/agent` | estimators, GLFT quoting, market maker, baselines, adapter interface |
| `src/mm/risk` | limits, own-order tracker, pre-trade gate and kill switch |
| `src/mm/runner`, `analytics` | scenarios, sweeps, tournament, metrics, report |
| `configs/` | six market regimes: calm, volatile, toxic, trending, flash_crash, thin |

## Strategy in brief

- Quotes: Gueant-Lehalle-Fernandez-Tapia closed form, with volatility and fill intensity
  `A·exp(-kappa·distance)` estimated online.
- Adverse selection: Beta posterior on the share of informed fills; it floors the half-spread,
  and above 0.6 the agent only reduces inventory.
- Fair value: microprice plus an order-flow-imbalance term whose weight is learned online.
- Jump detector: cancels everything and stands aside briefly.

## Invariants covered by tests

Book never crossed; price-time priority; no over-fills; fills at the resting price; positions
and cash sum to zero across participants; same seed gives the same fill log; worst-case position
within the cap for random hostile action sequences; own quotes never cross; kill switch only
allows flattening; spread non-decreasing in toxicity; inventory skew in the correct direction.

## Connecting to another venue

Strategies only see `MarketState` and return actions (`src/mm/agent/interface.py`). A live
venue needs one class implementing `ExchangeAdapter` that routes actions through `RiskGate`;
strategy and risk code stay unchanged.

Design notes: `docs/superpowers/specs/`. AI usage log: `docs/ai-audit-log.md`.
