# Adversarial Market-Making Agent

[![one-command run](https://github.com/KarunyaaLN/yubi-challenge/actions/workflows/one-command-run.yml/badge.svg)](https://github.com/KarunyaaLN/yubi-challenge/actions/workflows/one-command-run.yml)
[![tests: Linux, macOS, Windows](https://github.com/KarunyaaLN/yubi-challenge/actions/workflows/tests.yml/badge.svg)](https://github.com/KarunyaaLN/yubi-challenge/actions/workflows/tests.yml)

Checked on every push: the Docker one-command run (under 180 s), the full test suite on
Linux, macOS and Windows with Python 3.11 and 3.12, `ruff` lint, and line coverage of `src/`
(99%, must stay at or above 95%).

Yubi Engineering Campus Challenge, **Problem 3 – Adversarial Market-Making Agent**.

An automated market maker that continuously quotes a bid and an ask, skews against its
inventory, estimates how toxic (informed) the order flow is, and cannot breach its risk limits
whatever the strategy asks for. No exchange API was supplied, so the repository also contains
the exchange simulator, adversarial traders, a benchmark and tournament harness, and two
offline web pages (a results report and a step-by-step replay).

Contents: [Quick start](#quick-start-one-command) · [Without Docker](#run-without-docker) ·
[Expected output](#expected-output) · [CLI](#command-line-reference) ·
[Plug in your own bot](#plug-in-your-own-bot) · [Results](#results-at-a-glance) ·
[Architecture](#architecture) · [Invariants and tests](#invariants-and-the-tests-that-prove-them) ·
[Configuration](#configuration) · [Troubleshooting](#troubleshooting)

---

## Quick start (one command)

Requires Docker. From the repository root:

```bash
make run
```

or, without `make` (Linux, macOS, Windows PowerShell):

```bash
docker build -t yubi-mm . && docker run --rm -v "${PWD}/out:/app/out" yubi-mm
```

What it does, in order, inside a `python:3.12.8-slim` container:

1. Installs the hash-locked dependencies (`requirements.lock`, `pip --require-hashes`).
2. Runs the full test suite (`pytest -q`). If any test fails, it stops with a non-zero exit code.
3. Runs a benchmark sized to the time left in a 150 s budget (the budget is measured from container
   start, so a slower machine runs fewer seeds instead of overrunning).
4. Writes `out/report.html`, `out/replay.html` and `out/metrics.json` to the host's `out/` folder.

Success = exit code `0` and those three files present. GitHub Actions runs exactly this command
on a clean Ubuntu runner on every push ([workflow](.github/workflows/one-command-run.yml)) and fails
if build plus run exceeds 180 s; the badge above is that check.

## Run without Docker

Python **3.11 or 3.12** (64-bit). The lockfile carries hashes for every official numpy wheel on
Linux (x86_64, aarch64), macOS (Intel, Apple Silicon) and Windows.

Linux / macOS:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.lock
pip install --no-deps -e .
pytest -q
mm all --budget-s 150 --out out
```

Windows PowerShell:

```powershell
py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1
pip install --require-hashes -r requirements.lock
pip install --no-deps -e .
pytest -q
mm all --budget-s 150 --out out
```

Or with make: `make install`, then `make local` (tests + benchmark) or `make test`.

`pip install -e .` puts the `mm` command on the path and makes `python -m mm` work from any
folder. Without installing, run from the repository root with `PYTHONPATH=src`
(PowerShell: `$env:PYTHONPATH = "src"`); `pytest` needs nothing extra because `pyproject.toml`
sets its path.

## Expected output

`pytest -q` ends with `N passed` and no failures. `mm all` prints the tournament leaderboard, the ablation and
performance figures, then the output paths, e.g.:

```text
Tournament (8 seeds x 6 regimes, 60s each):
strategy      mean PnL              95% CI  Sharpe/h
glft_tox           -84           -121..-48      -3.2
glft_plain         -95           -130..-60      -4.9
...
ablation solo: ours - no toxicity = -20 (-50..+10), worst-5% 11 vs -2
ablation vs_rivals: ours - no toxicity = +32 (-2..+65), worst-5% -694 vs -1044

performance: {'python': '3.12.8', 'events_per_s': 85000, 'p50_us': 3, 'p99_us': 37, ...}
report: out/report.html
replay: out/replay.html
```

Exact numbers depend on how many seeds fit the budget; with a fixed seed count
(`mm bench --seeds 100 --duration 60`, about 15 minutes) every number is reproducible bit for bit.

| Output | What it is |
|---|---|
| `out/report.html` | Leaderboard, ablation, per-regime detail, interactive charts (hover any bar, line or dot). One offline file. |
| `out/replay.html` | Pick a market regime, press play or scrub: true value, our quotes and fills, inventory vs cap, toxicity estimate, PnL, event log. One offline file. |
| `out/metrics.json` | Machine-readable results: `environment` (seeds, duration, Python, events/s, decision latency), `sweep` (strategy → regime → metric → mean/lo/hi), `tournament` (leaderboard rows), `ablation` (paired differences with 95% CI). |

## Command line reference

| Command | Purpose |
|---|---|
| `mm all [--budget-s 150] [--out out]` | Sweep + tournament + ablation + report + replay, sized to the time budget. What Docker runs. |
| `mm bench [--seeds 20] [--duration 120] [--out out]` | Same, fixed size (fully reproducible). |
| `mm tournament [--seeds 10] [--duration 60] [--add FILE.py:CLASS]` | All strategies in one order book, across the six regimes; prints the leaderboard. |
| `mm run --scenario configs/toxic.toml [--strategy glft_tox] [--seed N] [--duration S] [--add FILE.py:CLASS]` | One scenario, one strategy; prints every metric and the fill-log hash. |
| `mm serve [--port 8000] [--host 127.0.0.1] [--out out]` | Local dashboard at http://127.0.0.1:8000: **Live** (stream a market: order book, trade tape, live charts, pause, speed, inject a flash crash), **Playground** (run and replay) and **Results** (the generated pages). |
| `mm arena [--seeds 3] [--duration 60] [--presets ...] [--add FILE.py:CLASS]` | Round robin: every pair of strategies trades head to head in every regime and seed; Bradley–Terry ratings, W-D-L record and a head-to-head matrix (`out/arena.html`). |
| `mm stress [--preset toxic] [--seeds 5] [--informed 0,1,2,4,8] [--latency-ms 0.1,0.5,1,2,5,10]` | Stress map: PnL heatmaps over informed traders × our latency, ours vs the fixed-spread bot (`out/stress.html`). |

Strategies: `glft_tox` (ours), `glft_plain` (ours without the toxicity layer, for ablation),
`fixed` (constant spread), `penny` (one tick better than the best quote). Benchmark seeds start
at 1000; development only used seeds below 1000. `python -m mm <command>` is equivalent to `mm <command>`.

## Dashboard and stress map

`mm serve` starts a local dashboard (standard library only, bound to 127.0.0.1) with three tabs:

- **Live** streams a market to the browser as it is simulated (server-sent events, 10 updates per
  simulated second at the chosen speed): a 10-level order book ladder with our orders highlighted,
  a trade tape that marks our fills and informed or sniper flow, and live charts of the true value,
  our quotes, inventory, the toxicity estimate and PnL. Pause, change speed, or press
  **Flash crash now** to drop the true value 40 ticks and watch the agent pull its quotes. Without
  an injected crash a live run trades exactly like the batch run (same fill-log hash).
- **Playground** runs a whole market at once (regime, seed, length, trader mix, latency, strategy,
  rival bots) and shows the summary and the replay of that run.
- **Results** shows `report.html`, `replay.html` and `stress.html` from the `out/` folder once
  `mm all` or `mm stress` has written them.

Every input is bounded, so nothing you type can tie the machine up for long.

To run the dashboard from the Docker image, publish the port and listen on all interfaces inside
the container (it prints a warning, because the dashboard has no login):

```bash
docker run --rm -p 8000:8000 yubi-mm python -m mm serve --host 0.0.0.0
```

`mm arena` is the tournament view: each pair of strategies (plus any `--add` bots) trades together
in one order book in every regime and seed, the higher final PnL wins the match, and the results are
fitted with a Bradley–Terry model, which, unlike sequential Elo updates, does not depend on match
order. 1500 is the average strategy and +400 means 10:1 odds.

`mm stress` answers "how much do informed traders and slow reactions cost?". Each cell of the
grid runs the same seeds with a different number of informed traders and a different order
latency for our agent; the page shows our PnL, the fixed-spread bot's PnL, and the paired
difference, with 95% intervals on hover and a plain table underneath.

## Plug in your own bot

Any class with `timer_ns`, `on_event(event, state)` and `on_timer(state)` can compete; see
[`examples/example_bot.py`](examples/example_bot.py) for a commented template.

```bash
mm tournament --seeds 5 --add examples/example_bot.py:ExampleBot
mm run --scenario configs/flash_crash.toml --add path/to/your_bot.py:YourBot --strategy YourBot
```

The bot receives a `MarketState` (best bid/ask and sizes excluding its own orders, a reference
mid, its position, PnL and live orders) and returns `PlaceOrder`, `CancelOrder` or `CancelAll`
actions (integer ticks and lots, `mm.core.types`). Its actions pass the same risk gate as ours,
so it cannot break the exchange invariants. To connect our agent to a real venue instead,
implement `ExchangeAdapter` in `src/mm/agent/interface.py` (`state()` and `submit()`); strategy
and risk code stay unchanged.

## Results at a glance

100 unseen seeds × 6 regimes, 60 s each (`mm bench --seeds 100`); PnL in ticks marked to the simulator's true value.

| Strategy | Solo PnL | Solo max drawdown | Peak inventory | Shared-book tournament PnL (95% CI) |
|---|---|---|---|---|
| **Ours: GLFT + toxicity** | 953 | **196** | **22** | **−84** (−121 to −48) |
| GLFT without toxicity | **973** | 217 | 24 | −95 (−130 to −60) |
| Penny jumper | 888 | 466 | 44 | −464 (−541 to −387) |
| Fixed spread | 781 | 512 | 45 | −380 (−497 to −263) |

- Under half the drawdown and inventory of the simple bots; first in the shared-book tournament,
  narrowly ahead of our own variant without the toxicity layer (the intervals overlap).
- Against rivals the toxicity layer gains +32 ticks a run (95% CI −2 to +65, borderline) and cuts
  the worst 5% of runs from −1,044 to −694. Alone it costs 20 ticks (−50 to +10), most of it in
  calm markets.
- Honest limits: simple bots earn more alone in calm, volatile, toxic and flash-crash markets; ours
  win trending and thin markets and the mean. Details in `SUBMISSION.md`.

## Architecture

```
 true value (jump-diffusion; volatility, jumps and drift drawn per seed; never visible to the agent)
        |
 background traders: noise, informed (sees value 1 s ahead), momentum, latency sniper, passive depth
        | orders, each with its own latency
        v
 Exchange: price-time order book, self-trade prevention, post-only, IOC, fees  --> integer ledger
        ^                                   | events (book top, trades, own fills), after latency
        |                                   v
   Risk gate  <-- proposed actions --  Strategy  <-- SimAdapter (book without own orders, own fills only)
```

One discrete-event loop (`heapq` keyed by time in ns and a sequence number) drives everything,
so runs are deterministic: the same seed gives a byte-identical fill log.

| Path | Contents |
|---|---|
| `src/mm/core/types.py` | Orders, fills, actions, events (frozen dataclasses; prices in ticks, cash in 1/100 tick) |
| `src/mm/exchange/` | `order_book.py` matching; `engine.py` latency, fees, event fan-out |
| `src/mm/sim/clock.py` | Discrete-event clock |
| `src/mm/accounting/ledger.py` | Cash, position, fees, PnL per participant (integers, exact) |
| `src/mm/market/` | `fundamental.py` value process and regimes; `participants.py` background traders |
| `src/mm/agent/` | `market_maker.py` our strategy; `quoting.py` GLFT; `estimators.py` online estimates; `interface.py` adapter; `baselines.py` rivals; `plugins.py` outside bots |
| `src/mm/risk/` | `limits.py` (values and reasons), `tracker.py` (own orders incl. in-flight), `gate.py` |
| `src/mm/runner/` | `scenario.py` one run; `benchmark.py` sweep, tournament, paired ablation |
| `src/mm/analytics/` | `metrics.py`, `report.py`, `replay.py` and their HTML templates |
| `src/mm/cli.py` | Command line |
| `configs/` | Six regimes: calm, volatile, toxic, trending, flash_crash, thin |
| `examples/` | Template for an outside bot |
| `tests/` | Unit, property-based (Hypothesis), scenario, determinism, server and page tests |
| `docs/` | Design spec, implementation plan, AI audit log |

### Strategy in brief

- **Quotes:** Guéant–Lehalle–Fernandez-Tapia closed form. Fill intensity `A·exp(−κ·distance)`
  and volatility are estimated online; risk aversion γ is derived from the inventory cap (at the
  cap, the inventory skew equals one full spread), not fitted to data.
- **Adverse selection:** each fill is marked out after 2 s; α is the size-weighted share of fills
  followed by a move of more than 1.5σ√τ against us, minus the share followed by as large a move
  for us (uninformed flow crosses both about equally, so its noise cancels). α floors the
  half-spread at α × typical adverse move; above α = 0.6 only inventory-reducing quotes remain.
- **Fair value:** microprice plus an order-flow-imbalance term with an online-learned weight.
- **Jumps:** a move larger than max(4σ, 4 ticks) in 1 s cancels all quotes for 0.5 s.

## Invariants and the tests that prove them

| Invariant | Test(s) |
|---|---|
| Book never crossed; price-time priority; fills at resting price; no order over-filled | `tests/test_order_book.py::test_invariants_hold` (Hypothesis, random order streams) |
| Positions and cash sum to zero across all participants; ledger reconciles with fills | `test_ledger.py::test_zero_sum_and_reconciles`, `test_scenario.py::test_ledger_zero_sum_after_run` |
| Worst-case position (incl. in-flight orders) never exceeds the cap, for any action sequence | `test_risk.py::test_worst_case_position_never_exceeds_limit` (Hypothesis), `test_inflight_order_counts_toward_limit` |
| A strategy cannot bypass the gate by tampering with its view | `test_market_maker.py::test_strategy_cannot_breach_cap_by_mutating_its_view` |
| Own quotes never cross, checked on the exchange's real book after every event | `test_adversarial.py::test_own_orders_never_cross_inside_the_exchange_book` |
| After the kill switch only position-reducing trades occur | `test_risk.py::test_kill_switch_cancels_all_and_only_allows_reducing`, `test_adversarial.py::test_kill_switch_fires_end_to_end_and_only_flattens` |
| No quoting without an external reference price; resumes when it returns | `test_market_maker.py::test_stops_quoting_when_external_book_empties_and_resumes` |
| No lookahead: position reflects only fills already reported to the agent | `test_market_maker.py::test_position_only_reflects_fills_already_reported` |
| Same seed, same fill log | `test_scenario.py::test_same_seed_same_hash_and_different_seed_differs` |
| Quotes finite and ordered on cold start; skew in the right direction; spread non-decreasing in toxicity | `test_quoting.py` |
| Inventory skew never pushes a quote through fair value (no paying up to unwind) | `test_quoting.py::test_quotes_never_cross_fair_value` (Hypothesis) |
| A small fixed benchmark never gets worse than the committed baseline | `test_benchmark_drift.py` |
| Hostile regimes (90% informed, flash crash, zero liquidity, rival undercutting) keep every limit | `test_adversarial.py` |

Run one group: `pytest -q tests/test_risk.py`. Hypothesis runs with a fixed (derandomized) profile
by default so results are repeatable; `HYPOTHESIS_PROFILE=dev` explores fresh random cases.

## Configuration

Scenario files (`configs/*.toml`) take `preset`, `seed`, `duration_s` and optional tables
`[counts]` (traders per kind: `noise`, `informed`, `momentum`, `sniper`, `lp`), `[fees]`
(`maker_subticks`, `taker_subticks`, per lot, 100 sub-ticks = 1 tick) and `[risk]`
(`q_max`, `max_order_qty`, `max_open_orders`, `orders_per_s`, `burst`, `price_band_ticks`,
`max_drawdown_subticks`). Example:

```toml
preset = "toxic"
seed = 7
duration_s = 120.0
[counts]
informed = 8
[risk]
q_max = 30
```

Environment variables: `MM_START_EPOCH` (set by the container; the benchmark subtracts time
already spent from its budget), `HYPOTHESIS_PROFILE` (`ci` default, or `dev`).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `No module named mm` | Run `pip install --no-deps -e .`, or set `PYTHONPATH=src` and run from the repository root. |
| `THESE PACKAGES DO NOT MATCH THE HASHES` or no matching distribution | Python must be 3.11 or 3.12, 64-bit. Use Docker otherwise. |
| `docker run` stays in "Created" or cannot write `out/` | Docker Desktop must be running and allowed to share the folder; the image itself is verified in CI. |
| Benchmark numbers differ between runs of `mm all` | The seed count adapts to machine speed; use `mm bench --seeds N` for fixed, reproducible numbers. |

## Documents

- `SUBMISSION.md`: the challenge write-up (problem, approach, maths, invariants, benchmarks, trade-offs, AI audit).
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): units, the event loop, the life of an order, data structures.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): setup, ground rules, checks, and how to add strategies, traders or regimes.
- `docs/superpowers/specs/2026-12-04-adversarial-market-maker-design.md`: design and rationale.
- `docs/superpowers/plans/2026-12-04-adversarial-market-maker.md`: implementation plan.
- `docs/ai-audit-log.md`: every AI-introduced flaw we caught, with diagnosis and fix.
- [`docs/DEFENCE.md`](docs/DEFENCE.md): likely technical-defence questions with short answers.

## Credits

| Contributor | GitHub | Contribution |
|---|---|---|
| Karunyaa LN | [@KarunyaaLN](https://github.com/KarunyaaLN) | Project owner; Yubi Engineering Campus Challenge submission (Problem 3) |
| Kishaunjith S | [@kishaunjith-S](https://github.com/kishaunjith-S) | Contributor: contributing and architecture guides, live dashboard and playground (`mm serve`), stress map (`mm stress`), arena (`mm arena`), pull-request CI |

Built with [Claude Code](https://claude.com/claude-code) as an AI pair programmer; every flaw it
introduced that we caught is recorded in [`docs/ai-audit-log.md`](docs/ai-audit-log.md).
