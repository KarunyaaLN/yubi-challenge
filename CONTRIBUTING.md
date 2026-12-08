# Contributing

How to set up, change and extend the market-making agent and its simulator without breaking
the guarantees the project is built on. For how the parts fit together, read
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) first.

## Set up

Python 3.11 or 3.12 (64-bit).

```bash
python -m venv .venv
. .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install --require-hashes -r requirements.lock
pip install --no-deps -e .
pytest -q                       # every test should pass in about 30-60 s
```

Docker users can run everything with `make run` instead (see `README.md`).

## Ground rules

The tests and the design rely on these. A change that breaks one needs a written reason in its
pull request.

1. **Integers for money and prices.** Prices are whole ticks, quantities whole lots, cash and
   fees whole sub-ticks (100 per tick), time whole nanoseconds. No floats in the order book, the
   matching engine or the ledger; that keeps the zero-sum and reconciliation tests exact.
2. **Every action passes the risk gate.** Strategies never call the exchange. They return
   actions to `SimAdapter`, which sends them through `RiskGate.filter`. Do not add a path around it.
3. **No lookahead.** A strategy may only use what `MarketState` and the events it receives tell
   it. It never sees the true value, other traders' private data, or fills before their
   reporting latency has passed.
4. **Determinism.** Same seed, same fill log. Draw randomness only from the generators the runner
   hands out; never use `random`, the wall clock or the iteration order of an unordered set inside
   the simulation.
5. **No tuning to benchmark seeds.** Development and tests use seeds below 1000; reported
   benchmarks use 1000 and above. A default value needs a stated reason (see the docstrings in
   `risk/limits.py` and `agent/market_maker.py`), never "it scored best on these seeds".
6. **Test first.** Write the test, watch it fail for the right reason, then make it pass. A bug
   fix starts with a test that reproduces the bug.

## Checks a change must pass

| Check | Command | Also in CI |
|---|---|---|
| Test suite | `pytest -q` | Linux, macOS, Windows × Python 3.11, 3.12 |
| Lint | `ruff check src tests examples` (ruff 0.8.4) | yes |
| Coverage of `src/` at or above 95% | `coverage run --source=src/mm -m pytest -q` then `coverage report --fail-under=95` | yes |
| One-command run under 180 s | `make run` | Docker on Ubuntu |
| Determinism | `tests/test_scenario.py::test_same_seed_same_hash_and_different_seed_differs` | yes |

For a change meant to be behaviour-neutral (a refactor or a speed-up), prove it: record the
fill-log hashes of a few fixed scenarios before and after (`mm run ... --seed N` prints
`fill_log_hash`) and confirm they are identical.

## Common changes

### Add or change a strategy

1. Write a class with `timer_ns`, `on_event(event, state)` and `on_timer(state)` that returns lists
   of `PlaceOrder`, `CancelOrder` or `CancelAll` (`src/mm/core/types.py`).
   `examples/example_bot.py` is a complete minimal example.
2. Try it without touching the code base: `mm tournament --seeds 5 --add path/to/my_bot.py:MyBot`.
3. To make it a built-in strategy, add it to `STRATEGIES` in `src/mm/agent/baselines.py` and update
   `tests/test_market_maker.py::test_registry_has_all_strategies`. Every built-in strategy runs in
   `mm bench` and `mm all`, so check that the one-command run still fits its time budget.
4. Add tests for the behaviour you care about (quoting rules, inventory, withdrawal) next to the
   existing ones in `tests/test_market_maker.py` and `tests/test_adversarial.py`.

### Add a kind of background trader

1. Subclass `Participant` in `src/mm/market/participants.py`. Use `self.rng` for every random
   choice and `self.send(...)` for orders; read the book through `self.ctx.exchange.book`.
2. Register it in `KINDS` in `src/mm/runner/scenario.py` with its order-entry latency, and give it a
   count in `_BASE_COUNTS` (0 if it should only appear in some regimes).
3. Test that it does what its name says (for example, informed traders have positive markouts:
   `tests/test_scenario.py::test_informed_traders_have_positive_markout`) and that the risk
   invariants still hold with it present.

### Add a market regime

1. Add its parameter ranges to `PRESETS` in `src/mm/market/fundamental.py`.
2. Add its trader mix to `_COUNT_OVERRIDES` in `src/mm/runner/scenario.py`.
3. Add `configs/<name>.toml`; `tests/test_scenario.py::test_every_preset_has_a_config_file`
   enforces this.
4. The regime then appears in every benchmark, tournament and the replay page automatically.

### Change a risk limit

Edit `RiskLimits` in `src/mm/risk/limits.py` and update its docstring with the reason. Limits are
hard guarantees, so run the property-based tests with more examples than usual before relying on
the change: `HYPOTHESIS_PROFILE=dev pytest tests/test_risk.py`.

### Connect to a real venue

Implement `ExchangeAdapter` (`state()` and `submit()`) in `src/mm/agent/interface.py`, keeping
`RiskGate` in the path. Strategy and risk code should not need to change.

## Commits and pull requests

- One logical change per commit; the message says what changed and why.
- A pull request says how the change was verified: tests added, hashes compared, and the timing of
  the one-command run if it could be affected.
- Results quoted in `README.md` or `SUBMISSION.md` come from `mm bench --seeds 20 --duration 60` on
  seeds 1000 and up, with the machine stated.
