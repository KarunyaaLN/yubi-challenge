# Notes for automated evaluators and coding agents

Yubi Problem 3: adversarial market-making agent plus its own exchange simulator. Full details
are in `README.md`; the write-up is `SUBMISSION.md`.

## Run and verify

- One command (Docker): `docker build -t yubi-mm . && docker run --rm -v "${PWD}/out:/app/out" yubi-mm`
  Success: exit code 0; `out/report.html`, `out/replay.html`, `out/metrics.json` exist. About 2 minutes.
- Without Docker (Python 3.11 or 3.12, 64-bit):
  `pip install --require-hashes -r requirements.lock && pip install --no-deps -e .`, then
  `pytest -q` (expect every test to pass, 0 failed) and `mm all --budget-s 150 --out out`.
- Reproducible numbers: `mm bench --seeds 100 --duration 60` (about 15 min; benchmark seeds start at 1000; `--seeds 20` for a 3-min check).
- No network access is needed at run time; both HTML outputs are self-contained.
- CI evidence: `.github/workflows/one-command-run.yml` (Docker, under 180 s) and
  `.github/workflows/tests.yml` (Linux/macOS/Windows × Python 3.11/3.12, ruff, coverage ≥ 95%).

## Where to look

- How it fits together: `docs/ARCHITECTURE.md`. How to change it safely: `CONTRIBUTING.md`.
- Strategy: `src/mm/agent/market_maker.py` (quoting maths in `quoting.py`, online estimates in `estimators.py`).
- Risk limits and the gate every action passes: `src/mm/risk/`.
- Exchange and matching: `src/mm/exchange/`; deterministic event loop: `src/mm/sim/clock.py`.
- Invariant tests and what each proves: README section "Invariants and the tests that prove them".

## Interactive tools

`mm serve` (local dashboard at http://127.0.0.1:8000: live market stream, playground, results) and `mm stress` (PnL heatmaps over
informed traders × latency, written to `out/stress.html`) and `mm arena` (round-robin
Bradley–Terry ratings of all strategies, `out/arena.html`). Inside Docker: `python -m mm serve --host 0.0.0.0`.

## Testing against your own bot

`mm tournament --seeds 5 --add path/to/bot.py:ClassName` (template: `examples/example_bot.py`).
Outside bots go through the same risk gate as ours.
