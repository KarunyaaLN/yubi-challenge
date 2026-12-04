# Adversarial Market-Making Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A seedable LOB exchange simulator with adversarial traders, a GLFT + Bayesian-toxicity market maker behind a hard risk gate, an invariant test suite, and a benchmark/tournament HTML report — runnable with one command in < 3 minutes.

**Architecture:** Discrete-event simulation (`heapq` clock, integer ns). Integer-tick order book with price-time matching inside an `Exchange` that adds latency, fees, STP and event fan-out. Strategies see a `MarketState` snapshot and emit `Action`s; a `SimAdapter` routes every action through `RiskGate` before it reaches the exchange. Analytics read the fill log + ledger.

**Tech Stack:** Python 3.12, numpy, matplotlib, pytest, hypothesis. Docker (`python:3.12.8-slim`), Make.

**Spec:** `docs/superpowers/specs/2026-12-04-adversarial-market-maker-design.md`

## Global Constraints

- Python 3.12; runtime deps only `numpy`, `matplotlib`; test deps `pytest`, `hypothesis`; all pinned with `==` in `requirements.lock`.
- Prices are integer ticks (> 0), quantities integer lots, cash and fees integer **sub-ticks** (`SUBTICKS_PER_TICK = 100`). No floats in book, engine or ledger.
- Default fees: maker 0, taker 20 sub-ticks/lot.
- Same seed + config ⇒ identical fill-log SHA-256.
- No parameter tuned to specific seeds; every default has a stated rationale in code comments or docs.
- `make run` builds and runs tests + sample benchmark end-to-end in < 180 s wall time.
- Repo layout: `README.md`, `SUBMISSION.md` (≤ 800 words, PDF template), `Dockerfile`, `src/`, `tests/`.
- Git: repo-local identity `KarunyaaLN <lnkarunyaa@gmail.com>` (already set). The local hooks block the excluded name; never bypass with `--no-verify`. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Log every AI mistake caught during the build in `docs/ai-audit-log.md` (date, what was wrong, diagnosis, fix) — feeds SUBMISSION §8.
- Freeze at Sun 2026-12-06 15:00 IST.

## Review Focus

1. **CRLF line endings from the Windows checkout** reach the Linux container and break shell scripts / make → `.gitattributes` forces LF; Task 1 test asserts no tracked text file contains `\r\n`.
2. **Degenerate estimator inputs** (no fills yet, zero volatility, a single mid, NaN-free but tiny κ) → quotes stay finite, positive and `bid < ask`; Task 7 test `test_quotes_finite_on_cold_start`.
3. **Price driven to ≤ 0 by a flash crash** → fundamental is floored at 1 tick and the book rejects `price <= 0`; tests in Tasks 2 and 5.
4. **Empty or one-sided book for a long stretch** (no reference price) → the market maker does not quote until a reference exists, and resumes afterwards; Task 9 test `test_no_quotes_without_reference`.
5. **Slower judge machine pushes the run past 3 minutes** → `mm all --budget-s` scales seeds down to fit; Task 12 test asserts the quick sweep finishes under its budget.

---

## File Structure

```
pyproject.toml  requirements.lock  Makefile  Dockerfile  .dockerignore  .gitattributes
configs/{calm,volatile,toxic,trending,flash_crash,thin}.toml
src/mm/__init__.py  src/mm/__main__.py  src/mm/cli.py
src/mm/core/types.py            # Side, Order, Fill, actions, events, constants
src/mm/sim/clock.py             # discrete-event scheduler
src/mm/exchange/order_book.py   # price-time LOB + matching + STP
src/mm/exchange/engine.py       # Exchange: latency, fees, rejections, event fan-out
src/mm/accounting/ledger.py     # cash/position/fees/PnL per participant
src/mm/market/fundamental.py    # regimes + pre-generated jump-diffusion path
src/mm/market/participants.py   # noise, informed, momentum, sniper, background LP
src/mm/agent/interface.py       # MarketState, Strategy, ExchangeAdapter, SimAdapter
src/mm/agent/estimators.py      # EWMA vol, fill-intensity fit, OFI, microprice, toxicity, jumps
src/mm/agent/quoting.py         # GLFT coefficients, gamma_from_budget, compute_quotes
src/mm/agent/market_maker.py    # MarketMaker strategy
src/mm/agent/baselines.py       # FixedSpreadMM, PennyJumper, ablation factory
src/mm/risk/limits.py  src/mm/risk/tracker.py  src/mm/risk/gate.py
src/mm/runner/scenario.py       # ScenarioConfig, load_scenario, run_scenario, RunResult
src/mm/runner/benchmark.py      # sweep + tournament
src/mm/analytics/metrics.py  src/mm/analytics/report.py
tests/conftest.py + tests/test_<module>.py per task
docs/ai-audit-log.md  README.md  SUBMISSION.md
```

---

### Task 1: Project skeleton and core types

**Files:**
- Create: `pyproject.toml`, `requirements.lock`, `.gitattributes`, `.dockerignore`, `src/mm/__init__.py`, `src/mm/core/__init__.py`, `src/mm/core/types.py`, `tests/conftest.py`, `tests/test_types.py`, `tests/test_repo_hygiene.py`, `docs/ai-audit-log.md`

**Interfaces:**
- Produces (`mm.core.types`):
  - `SUBTICKS_PER_TICK: int = 100`
  - `class Side(IntEnum): BUY = 1; SELL = -1` with `.opposite`
  - `@dataclass(frozen=True, slots=True) Order(order_id: int, owner: str, side: Side, price: int, qty: int, ts_ns: int, post_only: bool = False, ioc: bool = False)`
  - `Fill(fill_id: int, ts_ns: int, price: int, qty: int, maker_id: str, taker_id: str, maker_order_id: int, taker_order_id: int, taker_side: Side)`
  - Actions: `PlaceOrder(side: Side, price: int, qty: int, post_only: bool = True, ioc: bool = False)`, `CancelOrder(order_id: int)`, `CancelAll()`; `Action = PlaceOrder | CancelOrder | CancelAll`
  - `class RejectReason(StrEnum)`: `BAD_PRICE, BAD_QTY, POST_ONLY_CROSS, UNKNOWN_ORDER, RISK_POSITION, RISK_SIZE, RISK_OPEN_ORDERS, RISK_RATE, RISK_BAND, RISK_CROSS, RISK_KILLED, NO_REFERENCE`
  - Events (frozen, slots, all carry `ts_ns`): `BookTop(ts_ns, best_bid: int|None, best_ask: int|None, bid_size: int, ask_size: int)`, `TradePrint(ts_ns, price, qty, aggressor: Side)`, `Accepted(ts_ns, order: Order)`, `Rejected(ts_ns, order_id: int, reason: RejectReason)`, `Cancelled(ts_ns, order_id: int, qty: int)`, `Filled(ts_ns, fill: Fill, side: Side, remaining: int)`, `Timer(ts_ns)`; `Event` = union.

- [ ] **Step 1:** Write `pyproject.toml` (package `mm`, `src` layout, `requires-python = "==3.12.*"`, pytest `testpaths=["tests"]`, `pythonpath=["src"]`) and `requirements.lock` with exact pins: `numpy==2.1.3`, `matplotlib==3.9.2`, `pytest==8.3.3`, `hypothesis==6.115.5` plus matplotlib's transitive deps pinned (generate with `pip freeze` in a clean 3.12 venv and keep only `==` lines).
- [ ] **Step 2:** `.gitattributes`: `* text=auto eol=lf` and `*.png binary`. Renormalise: `git add --renormalize .`
- [ ] **Step 3:** `tests/conftest.py` registers hypothesis profile `ci` (`derandomize=True, max_examples=200, deadline=None`) and loads it.
- [ ] **Step 4: Write failing tests**

```python
# tests/test_types.py
def test_side_opposite(): assert Side.BUY.opposite is Side.SELL
def test_order_is_immutable():
    o = Order(1, "a", Side.BUY, 100, 5, 0)
    with pytest.raises(FrozenInstanceError): o.qty = 6
def test_place_order_defaults_post_only(): assert PlaceOrder(Side.BUY, 100, 1).post_only is True

# tests/test_repo_hygiene.py
def test_no_crlf_in_tracked_text_files():
    files = subprocess.run(["git","ls-files"],capture_output=True,text=True,check=True).stdout.split()
    bad = [f for f in files if not f.endswith(".png") and b"\r\n" in Path(f).read_bytes()]
    assert bad == []
```

- [ ] **Step 5:** Run `pytest -q` → FAIL (import errors). Implement `mm/core/types.py`. Run → PASS.
- [ ] **Step 6:** Create `docs/ai-audit-log.md` with a table header (Date | Tool | Flaw | Diagnosis | Fix) and the first entry: the design draft's GLFT/A–S formula mix-up caught by review on 2026-12-04.
- [ ] **Step 7:** Commit `feat: project skeleton and core types`.

---

### Task 2: Order book with matching

**Files:** Create `src/mm/exchange/order_book.py`, `tests/test_order_book.py`

**Interfaces:**
- Consumes: `Order`, `Fill`, `Side`, `RejectReason`.
- Produces: `class OrderBook` with
  - `submit(order: Order) -> SubmitResult`; `SubmitResult(fills: list[Fill], resting: Order | None, stp_cancelled: list[tuple[int, int]], reject: RejectReason | None)` — `stp_cancelled` is `(order_id, qty)` of the owner's own resting orders removed by STP.
  - `cancel(order_id: int) -> int` (qty removed; 0 if unknown/filled)
  - `best_bid() -> int | None`, `best_ask() -> int | None`, `size_at(side: Side, price: int) -> int`, `depth(side: Side, levels: int) -> list[tuple[int, int]]`
  - `remaining(order_id: int) -> int`, `open_orders(owner: str) -> list[Order]` (with current remaining qty)

Data structure (spec 5.2): per side `dict[int, deque[[order_id, remaining]]]` + sorted price list via `bisect` (bids stored negated or searched from the end); `order_id → (side, price)` index; cancel marks the entry's remaining = 0 and removes the price level lazily when its deque front is empty. Matching walks the opposite side best-first, fills at the resting price, decrements both. STP: if the front resting order belongs to the incoming owner, cancel the resting order (cancel-oldest) and continue. `post_only` that would cross → reject `POST_ONLY_CROSS`. `ioc` remainder is dropped, never rested. `price <= 0` → `BAD_PRICE`; `qty <= 0` → `BAD_QTY`. Fill ids from an internal counter.

- [ ] **Step 1: Write failing tests**

```python
def test_rest_and_top(): b=OrderBook(); b.submit(o(1,"a",BUY,99,5)); b.submit(o(2,"b",SELL,101,3)); assert (b.best_bid(), b.best_ask())==(99,101)
def test_fill_at_resting_price(): ... taker BUY 102 x2 vs resting SELL 101 → one Fill price 101 qty 2
def test_price_time_priority(): two SELL 101 (ids 1 then 2); BUY 101 x1 fills id 1
def test_partial_then_rest(): BUY 102 x5 vs SELL 101 x3 → fill 3, rest BUY 102 x2, best_bid 102
def test_ioc_never_rests(): ioc BUY 102 x5 vs SELL 101 x3 → resting is None
def test_post_only_cross_rejected(): reject == POST_ONLY_CROSS, book unchanged
def test_stp_cancels_own_resting(): own SELL 101 then own BUY 101 → no fill, stp_cancelled == [(1, qty)]
def test_cancel_returns_remaining_and_unknown_is_zero()
def test_nonpositive_price_rejected(): price 0 and -5 → BAD_PRICE   # Review Focus 3

@given(random op sequences: submit(random side/price 90..110/qty 1..10/flags, 4 owners) | cancel(random known id))
def test_invariants_hold(ops):
    # after every op: best_bid < best_ask when both exist                      (inv 1)
    # every order: filled + resting + cancelled == submitted, filled <= qty   (inv 3)
    # every fill.price == price of the maker order                             (inv 4)
    # fills against same level come out in ascending maker order_id           (inv 2)
```

- [ ] **Step 2:** `pytest tests/test_order_book.py -q` → FAIL. Implement. → PASS.
- [ ] **Step 3:** Commit `feat: price-time order book with STP and invariant tests`.

---

### Task 3: Clock and Exchange engine

**Files:** Create `src/mm/sim/clock.py`, `src/mm/exchange/engine.py`, `tests/test_engine.py`

**Interfaces:**
- Produces:
  - `class Clock`: `now_ns: int`; `schedule(t_ns: int, fn: Callable[[], None]) -> None` (raises if `t_ns < now_ns`); `run_until(t_end_ns: int) -> None`. Heap of `(t_ns, seq, fn)`; `seq` monotonic for deterministic ties.
  - `FeeSchedule(maker_subticks: int = 0, taker_subticks: int = 20)` (frozen dataclass, per lot).
  - `class Exchange(clock: Clock, fees: FeeSchedule)`:
    - `register(pid: str, latency_ns: int, on_event: Callable[[Event], None]) -> None`
    - `send(pid: str, action: Action) -> int` — returns the assigned order id for `PlaceOrder` (ids allocated at send time, monotonic), else 0; action is applied at `now + latency(pid)`.
    - `add_fill_listener(fn: Callable[[Fill], None])` — synchronous, used by the ledger and the run log.
    - `book: OrderBook` (read-only use by runner/analytics).
  - Event delivery: private events (`Accepted/Rejected/Cancelled/Filled`) to the owner, and public `BookTop` (only when top changes) + `TradePrint` to every registered pid, each delivered at `apply_time + latency(recipient)`.
  - `CancelAll` cancels every open order of that pid at apply time (one `Cancelled` per order).

- [ ] **Step 1: Write failing tests**

```python
def test_clock_orders_ties_by_schedule_sequence()
def test_clock_rejects_past_schedule()
def test_order_applies_after_latency(): latency 5_000 ns; book empty at t=4_999, has order at t=5_000
def test_lower_latency_wins_race(): sniper (100ns) and mm cancel (1_000ns) sent same t → sniper fills first
def test_events_delivered_with_recipient_latency()
def test_cancel_all_cancels_every_open_order()
def test_rejected_post_only_emits_rejected_event()
def test_stp_emits_cancelled_to_owner()
```

- [ ] **Step 2:** Run → FAIL; implement; run → PASS.
- [ ] **Step 3:** Commit `feat: discrete-event clock and exchange engine`.

---

### Task 4: Ledger

**Files:** Create `src/mm/accounting/ledger.py`, `tests/test_ledger.py`

**Interfaces:**
- Consumes: `Fill`, `FeeSchedule`, `SUBTICKS_PER_TICK`.
- Produces: `class Ledger(fees: FeeSchedule)`: `on_fill(fill: Fill) -> None`; `position(pid) -> int`; `cash(pid) -> int` (sub-ticks); `fees_paid(pid) -> int` (sub-ticks, negative = rebate); `exchange_fees() -> int`; `realized_pnl(pid) -> int` (average-cost); `pnl(pid, mark_tick: int) -> int` = `cash + position*mark*SUBTICKS_PER_TICK`; `pids() -> list[str]`.
- Buyer cash −= `price*qty*100 + fee`, seller cash += `price*qty*100 − fee`; exchange collects fees.

- [ ] **Step 1: Write failing tests**

```python
def test_single_fill_cash_and_position(): maker sells 3@101 to taker → taker pos +3, cash -(30300+60); maker pos -3, cash +30300
def test_average_cost_realized_pnl(): buy 2@100, buy 2@102, sell 4@103 → realized == (103*4 - 404)*100
@given(random fill sequences among 4 pids)
def test_zero_sum(fills):   # inv 5
    assert sum(L.position(p) for p in L.pids()) == 0
    assert sum(L.cash(p) for p in L.pids()) + L.exchange_fees() == 0
def test_reconciles_with_fill_log(): recompute cash/pos for one pid from raw fills == ledger   # inv 6
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: integer ledger with zero-sum tests`.

---

### Task 5: Fundamental process, participants, scenario runner

**Files:** Create `src/mm/market/fundamental.py`, `src/mm/market/participants.py`, `src/mm/runner/scenario.py`, `src/mm/risk/limits.py` (the `RiskLimits` dataclass exactly as specified in Task 8, created here because `ScenarioConfig` needs it), `configs/*.toml`, `tests/test_market.py`, `tests/test_scenario.py`

**Interfaces:**
- Produces (`fundamental`):
  - `RegimeParams(sigma: float, jump_rate: float, jump_std: float, drift: float)` — sigma in ticks/√s, jump_rate per s, jump_std in ticks, drift ticks/s.
  - `PRESETS: dict[str, dict[str, tuple[float, float]]]` — per preset a `(low, high)` range per field; `flash_crash` additionally forces one jump of −(30..60) ticks at a random time in the middle third.
  - `sample_regime(rng: np.random.Generator, preset: str) -> RegimeParams`
  - `FundamentalPath.generate(rng, params, start_tick: float, duration_ns: int, dt_ns: int = 10_000_000) -> FundamentalPath`; `.value_at(t_ns: int) -> float` (step-held, floored at 1.0); `.jump_times_ns: list[int]`.
- Produces (`participants`): base `class Participant(pid: str, latency_ns: int, kind: str)` with `start(ctx: SimContext) -> None` and `on_event(ev: Event) -> None`; `SimContext(clock, exchange, rng, fundamental, duration_ns)`. Kinds and behaviour per spec 5.3:
  - `NoiseTrader(rate_per_s, limit_prob=0.3)` — Poisson; market = IOC at ±10 ticks through the touch.
  - `InformedTrader(rate_per_s, horizon_ns, noise_std, edge_ticks)` — looks at `value_at(now + horizon) + N(0, noise_std)`, sends IOC if edge vs touch > `edge_ticks`.
  - `MomentumTrader(rate_per_s, lookback_ns, threshold_ticks)`.
  - `LatencySniper(latency_ns=100)` — at each `jump_times_ns`, IOC through every stale quote on the wrong side of the new value.
  - `BackgroundLP(levels=5, offset_ticks=4, size)` — refreshes passive depth around `value_at(now)` every 1 s.
- Produces (`scenario`):
  - `ScenarioConfig(seed: int, preset: str, duration_s: float, counts: dict[str,int], latency_ns: dict[str,int], fees: FeeSchedule, risk: RiskLimits, mm_latency_ns: int = 1_000_000)`; `load_scenario(path: Path) -> ScenarioConfig` via `tomllib`.
  - `RunResult(fills: list[Fill], ledger: Ledger, mids: list[tuple[int, float]], fundamental: FundamentalPath, kinds: dict[str, str], quotes: dict[str, list[tuple[int, int|None, int|None]]], gate_stats: dict[str, Counter], fill_log_hash: str)`
  - `run_scenario(cfg: ScenarioConfig, strategies: dict[str, Callable[[], Strategy]]) -> RunResult` — one RNG `np.random.default_rng(cfg.seed)`, child RNGs via `spawn` in fixed order; `fill_log_hash` = SHA-256 over the `repr` of each fill tuple. (`Strategy`, `RiskLimits`, `SimAdapter` come from Tasks 6/8/9; until then run with `strategies={}`.)

- [ ] **Step 1: Write failing tests**

```python
def test_regime_sampled_within_preset_ranges()  # every preset, 50 seeds
def test_fundamental_floored_at_one_tick(): flash_crash with start_tick 20 → min value >= 1.0   # Review Focus 3
def test_flash_crash_has_big_jump()
def test_informed_trader_profits_vs_fundamental(): run toxic preset with only background LP + informed → informed pnl marked at final fundamental > 0
def test_book_nonempty_most_of_run(): calm preset → both sides present ≥ 95% of BookTop events
def test_same_seed_same_hash(): run twice → equal fill_log_hash   # inv 7
def test_different_seed_different_hash()
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: fundamental process, adversarial participants, scenario runner`.

---

### Task 6: Estimators

**Files:** Create `src/mm/agent/estimators.py`, `tests/test_estimators.py`

**Interfaces:**
- Produces:
  - `EwmaVol(halflife_s: float = 30.0, prior_sigma: float = 1.0)`: `update(t_ns, mid) -> None`; `.sigma -> float` (ticks/√s, time-scaled returns, ≥ 1e-6).
  - `FillIntensity(window_s: float = 300.0, prior_A: float = 1.0, prior_kappa: float = 0.5)`: `record_exposure(t_ns, side: Side, delta_ticks: float, dt_ns: int)`, `record_fill(t_ns, side: Side, delta_ticks: float)`, `.params() -> tuple[float, float]` — weighted least squares of `log(fills/exposure_s)` on δ over 1-tick buckets; shrink to priors with pseudo-counts; clip `A ∈ [0.01, 100]`, `κ ∈ [0.05, 5]`.
  - `OfiSignal(window_ns: int = 1_000_000_000)`: `update(top: BookTop)`; `.value -> float` in [−1, 1] (Cont–Kukanov–Stoikov OFI over the window / total top volume).
  - `OfiBeta(halflife_s: float = 60.0, ridge: float = 1.0, clip: float = 2.0)`: `update(ofi: float, future_dmid: float)`, `.beta -> float`.
  - `microprice(bid: int, ask: int, bid_size: int, ask_size: int) -> float`.
  - `ToxicityPosterior(prior_a=1.0, prior_b=9.0, forget=0.98, horizon_ns=1_000_000_000, k=1.0)`: `on_fill(t_ns, side: Side, price: int, mid: float)`, `on_mid(t_ns, mid: float, sigma: float)` resolves fills older than horizon: adverse if signed mid move against us `> k·σ·√τ`; Beta update with forgetting on both counts; `.alpha -> float` (posterior mean); `.informed_move -> float` (EWMA of |move| on adverse fills, prior 1 tick).
  - `JumpDetector(j: float = 4.0)`: `update(t_ns, mid, sigma) -> bool`.

- [ ] **Step 1: Write failing tests**

```python
def test_ewma_vol_recovers_known_sigma(): simulated BM σ=2 ticks/√s, 1h at 100ms → |est-2| < 0.2
def test_fill_intensity_recovers_A_kappa(): synthetic fills from A=2, κ=0.8 → within 20%
def test_fill_intensity_uses_priors_without_data()
def test_microprice_leans_to_thin_side(): bid 99 x10, ask 101 x1 → microprice > 100
def test_toxicity_rises_with_adverse_fills_and_decays_after()
def test_toxicity_stays_low_on_noise_fills()
def test_jump_detector_flags_large_move_only()
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: online estimators`.

---

### Task 7: GLFT quoting

**Files:** Create `src/mm/agent/quoting.py`, `tests/test_quoting.py`

**Interfaces:**
- Produces:
  - `glft_coefficients(sigma: float, A: float, kappa: float, gamma: float) -> tuple[float, float]` returning `(c1, c2)` exactly as spec 5.4 step 2.
  - `gamma_from_budget(sigma: float, A: float, kappa: float, q_max_units: float) -> float` — bisection on `γ ∈ [1e-4, 10]` for `q_max_units·c2 = 2·(c1 + ½c2)` (reservation shift at the limit = one full spread). Called with reference params (σ=1, A=1, κ=0.5) at construction and recorded in the run log.
  - `QuoteDecision(bid_px: int | None, ask_px: int | None, bid_qty: int, ask_qty: int)`
  - `compute_quotes(fair: float, q_units: float, c1: float, c2: float, delta_gm: float, min_half: float, q_max_units: float, base_size: int) -> QuoteDecision` — `half = max(c1 + c2/2, delta_gm, min_half)`, `r = fair − q_units·c2`, bid `floor(r − half)`, ask `ceil(r + half)`, then if `bid >= ask`: `ask = bid + 1`; size on the inventory-adding side `= round(base_size·(1 − |q|/q_max))`, side omitted (px None) when size is 0; prices < 1 → that side None.

- [ ] **Step 1: Write failing tests**

```python
def test_glft_matches_hand_computed_values(): σ=1, A=1, κ=0.5, γ=0.1 → c1, c2 equal to formula evaluated with math (rel 1e-12)
def test_gamma_from_budget_satisfies_condition()
@given(fair, q in [-qmax, qmax], positive params)
def test_bid_below_ask(…)                                  # inv 9 (strategy side)
def test_long_inventory_lowers_both_quotes()                # inv 11
def test_short_inventory_raises_both_quotes()               # inv 11
@given(delta_gm increasing pairs) def test_spread_non_decreasing_in_toxicity()   # inv 12
def test_no_adding_side_at_limit(): q = q_max → bid side None when long
def test_quotes_finite_on_cold_start(): σ=1e-6, A=0.01, κ=5 → finite, bid<ask, both ≥ 1   # Review Focus 2
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: GLFT quoting with adverse-selection floor`.

---

### Task 8: Risk limits, order tracker, risk gate

**Files:** Create `src/mm/risk/tracker.py`, `src/mm/risk/gate.py`, `tests/test_risk.py` (`src/mm/risk/limits.py` already exists from Task 5)

**Interfaces:**
- Produces:
  - `RiskLimits(q_max: int = 50, max_order_qty: int = 10, max_open_orders: int = 10, orders_per_s: float = 50.0, burst: int = 20, price_band_ticks: int = 50, max_drawdown_subticks: int = 500_000)` frozen dataclass; field rationale in docstring.
  - `OrderTracker`: `on_sent(order_id: int, place: PlaceOrder, t_ns: int)`, `on_cancel_sent(order_id)`, `on_event(ev: Event)`; `.open_buy_qty`, `.open_sell_qty`, `.open_count`, `.own_best_bid -> int|None`, `.own_best_ask -> int|None`, `.live_ids() -> list[int]`. In-flight places and pending cancels count as live until `Rejected/Cancelled/Filled(remaining=0)` arrives.
  - `RiskGate(limits: RiskLimits)`: `filter(actions: list[Action], position: int, pnl_subticks: int, ref_mid: float | None, tracker: OrderTracker, now_ns: int) -> list[Action]`; `.killed: bool`; `.rejections: Counter[RejectReason]`. Rules in order: killed ⇒ only cancels and orders that strictly reduce |position| (worst-case including open orders); cancels always pass; `qty ≤ max_order_qty`; `open_count < max_open_orders`; token bucket; `ref_mid` None ⇒ `NO_REFERENCE`; `|price − ref_mid| ≤ band`; would-cross own opposite quote ⇒ `RISK_CROSS`; worst-case position `position + open_buy + qty ≤ q_max` (and sell mirror) else **clip qty** to the remaining room (reject if 0). Drawdown: track peak pnl; `peak − pnl > max_drawdown` ⇒ `killed = True` and append `CancelAll()`.

- [ ] **Step 1: Write failing tests**

```python
@given(st.lists(random actions incl. huge qty, crossing prices, far-band prices), random fill stream)
def test_worst_case_position_never_exceeds_limit(…)   # inv 8: simulate gate + tracker + random fills; assert |position ± open| <= q_max at every step
def test_own_quotes_never_cross()                      # inv 9
def test_band_and_rate_limit_enforced()                # inv 9
def test_kill_switch_only_allows_reducing_orders()     # inv 10
def test_kill_switch_emits_cancel_all()
def test_inflight_order_counts_toward_limit(): place 50 buys (not yet accepted) → next buy rejected
def test_no_reference_rejects_places()
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: independent risk gate with property-based invariant tests`.

---

### Task 9: Strategy interface, SimAdapter, MarketMaker, baselines

**Files:** Create `src/mm/agent/interface.py`, `src/mm/agent/market_maker.py`, `src/mm/agent/baselines.py`, `tests/test_market_maker.py`, `tests/test_adversarial.py`; Modify `src/mm/runner/scenario.py` (wire strategies through `SimAdapter`).

**Interfaces:**
- Produces (`interface`):
  - `MarketState(now_ns, best_bid, best_ask, bid_size, ask_size, last_trade: int|None, position: int, pnl_subticks: int, live_orders: tuple[Order, ...])`
  - `class Strategy(Protocol)`: `on_event(ev: Event, state: MarketState) -> list[Action]`; `on_timer(state: MarketState) -> list[Action]`; `timer_ns: int`.
  - `class ExchangeAdapter(Protocol)`: `submit(actions: list[Action]) -> None`; `state() -> MarketState`.
  - `SimAdapter(pid: str, exchange: Exchange, ledger: Ledger, strategy: Strategy, gate: RiskGate, clock: Clock)` — registers with the exchange, keeps an `OrderTracker`, schedules `Timer` every `strategy.timer_ns`, passes every strategy output through `gate.filter` then `exchange.send`, logs own quotes to `RunResult.quotes`. Reference mid = book mid, else last trade, else None.
- Produces (`market_maker`): `MMConfig(base_size: int = 5, min_half: float = 1.0, withdraw_alpha: float = 0.6, cooldown_ns: int = 500_000_000, timer_ns: int = 100_000_000, use_toxicity: bool = True, use_ofi: bool = True)`; `MarketMaker(cfg: MMConfig, limits: RiskLimits)` — flow per spec 5.4: update estimators on events; on timer/top change compute fair (microprice + β·OFI), `(A, κ)`, `σ`, `c1, c2`, `δ_GM = α·informed_move` (0 if `use_toxicity` False), quotes; withdraw (`CancelAll`) when `α > withdraw_alpha` or jump detected, for `cooldown_ns`; requote only if target px or qty differs from live order (cancel+replace that side).
- Produces (`baselines`): `FixedSpreadMM(half_ticks: int = 2, size: int = 5)`; `PennyJumper(size: int = 5)` (best bid+1 / best ask−1, never crossing); `ablation_no_toxicity() -> MarketMaker` (`use_toxicity=False, use_ofi=False`). `STRATEGIES: dict[str, Callable[[], Strategy]]` registry with keys `"glft_tox"`, `"glft_plain"`, `"fixed"`, `"penny"`.

- [ ] **Step 1: Write failing tests**

```python
# test_market_maker.py
def test_quotes_both_sides_in_calm_market()
def test_no_quotes_without_reference(): empty book for 30 s → no PlaceOrder reaches exchange; quotes appear after LP arrives   # Review Focus 4
def test_withdraws_on_high_toxicity_then_returns()
def test_requote_only_on_change(): stable inputs over 10 timers → no new orders
def test_inventory_mean_reverts(): calm 300 s → |mean position| < q_max/4
# test_adversarial.py (each: run_scenario with glft_tox, assert gate invariants + bounded loss)
@pytest.mark.parametrize("preset", ["toxic","flash_crash","thin","trending","volatile"])
def test_risk_invariants_hold_in_scenario(preset): max |position| <= q_max for all seeds 0..4
def test_loss_bounded_under_90pct_informed(): toxic with informed share 0.9 → pnl >= -max_drawdown - one-fill slack
def test_beats_fixed_spread_on_toxic_preset(): mean pnl over 10 seeds glft_tox > fixed
def test_rival_undercut_does_not_break_invariants(): penny jumper in same book
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. If `test_beats_fixed_spread_on_toxic_preset` fails, fix the model (estimators/withdrawal logic), never per-seed constants; log any AI-generated logic flaw found in `docs/ai-audit-log.md`.
- [ ] **Step 3:** Commit `feat: GLFT+toxicity market maker, baselines, adversarial scenario tests`.

---

### Task 10: Metrics and analytics

**Files:** Create `src/mm/analytics/metrics.py`, `tests/test_metrics.py`

**Interfaces:**
- Produces:
  - `Metrics(pnl_ticks: float, sharpe: float, max_drawdown_ticks: float, inv_mean: float, inv_std: float, inv_max_abs: int, fill_ratio: float, spread_captured_ticks: float, markouts: dict[str, float], adverse_cost_ticks: float, alpha_pred_mean: float | None, informed_share_true: float, gate_rejections: dict[str, int])`
  - `compute_metrics(result: RunResult, pid: str, interval_ns: int = 1_000_000_000) -> Metrics` — Sharpe = mean/std of per-interval PnL changes × √(intervals per hour) (state "per-hour Sharpe" in report); markouts at `100ms`, `1s`, `10s` = signed mid move after each own fill, averaged per lot, in ticks; `informed_share_true` = share of own fills whose taker kind is `informed` or `sniper`.
  - `mean_ci(xs: Sequence[float]) -> tuple[float, float, float]` (mean, lo, hi; t-critical table for n ≤ 30 embedded, 1.96 above).
  - `engine_throughput(result_events: int, wall_s: float) -> float` and decision-latency percentiles `latency_percentiles(samples_ns: list[int]) -> dict[str, float]` (p50, p99) — SimAdapter records `perf_counter_ns` around `strategy.on_*`.

- [ ] **Step 1: Write failing tests**

```python
def test_markout_sign(): synthetic: we buy at 100, mid goes to 98 → 1s markout == -2 (adverse)
def test_drawdown_on_known_series()
def test_mean_ci_known_values(): [1,2,3,4,5] → mean 3, half-width 2.776*sqrt(2.5)/sqrt(5)
def test_metrics_on_real_run_are_finite()
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: metrics, markouts, confidence intervals`.

---

### Task 11: Benchmark sweep, tournament, HTML report, CLI

**Files:** Create `src/mm/runner/benchmark.py`, `src/mm/analytics/report.py`, `src/mm/cli.py`, `src/mm/__main__.py`, `tests/test_benchmark.py`

**Interfaces:**
- Produces:
  - `run_sweep(presets: list[str], seeds: list[int], duration_s: float, strategy_keys: list[str]) -> SweepResult` — each strategy runs **alone** (as the only MM) on identical seeds; `SweepResult.table: dict[str, dict[str, list[Metrics]]]` (strategy → preset → per-seed).
  - `run_tournament(presets, seeds, duration_s, strategy_keys) -> TournamentResult` — all strategies trade in the **same** book per seed; ranking by mean PnL, Sharpe shown alongside (spec objective).
  - `write_report(sweep: SweepResult, tour: TournamentResult, perf: dict, out_dir: Path) -> Path` — `out/report.html` (single file, matplotlib Agg PNGs as base64: PnL CI bars by preset, inventory path, markout curve, α predicted vs true scatter, tournament leaderboard table) + `out/metrics.json`.
  - CLI (`python -m mm`): `run --scenario PATH --strategy KEY`, `bench [--seeds N] [--duration S]`, `tournament [...]`, `all [--budget-s 150]` — `all` estimates per-run time from one calibration run and picks the largest seed count (≥ 3) that fits the budget; prints the leaderboard and the report path.

- [ ] **Step 1: Write failing tests**

```python
def test_sweep_shapes(): 2 presets × 2 seeds × 2 strategies, 30 s → every cell has 2 Metrics
def test_tournament_ranks_all_strategies()
def test_report_is_single_self_contained_file(tmp_path): no "src=\"http" / external links; contains "<img src=\"data:image/png;base64,"
def test_cli_all_respects_budget(): `all --budget-s 20` finishes < 30 s wall   # Review Focus 5
```

- [ ] **Step 2:** Run → FAIL; implement; → PASS. Commit `feat: benchmark sweep, tournament mode, HTML report, CLI`.

---

### Task 12: Docker, Makefile, README, SUBMISSION

**Files:** Create `Dockerfile`, `Makefile`, `README.md` (replace), `SUBMISSION.md`

**Interfaces:** Consumes the CLI from Task 11.

- [ ] **Step 1:** `Dockerfile`: `FROM python:3.12.8-slim`; `PYTHONDONTWRITEBYTECODE=1 MPLBACKEND=Agg HYPOTHESIS_PROFILE=ci`; `pip install --no-cache-dir -r requirements.lock`; copy `src tests configs pyproject.toml`; `CMD ["sh","-c","pytest -q && python -m mm all --budget-s 120 --out /app/out"]`. `.dockerignore` excludes `.git`, `out`, caches.
- [ ] **Step 2:** `Makefile`: `run` = `docker build -t yubi-mm . && docker run --rm -v "$(CURDIR)/out:/app/out" yubi-mm`; `test` = `pytest -q`; `bench` = `python -m mm bench`.
- [ ] **Step 3: Verify timing:** run `make run` (or the two raw docker commands in PowerShell) from a clean `docker builder prune`-free state with a warm base image; record wall time. Expected: tests pass, report written, total < 180 s. If over, lower default durations — not test coverage.
- [ ] **Step 4:** `README.md`: one-command run (make + raw docker for Windows), architecture diagram (from spec §5), module map, how to add a tournament adapter (implement `ExchangeAdapter`), test/invariant list.
- [ ] **Step 5:** `SUBMISSION.md` following the PDF template exactly (header fields: Problem 3 – Adversarial Market-Making Agent; Candidate Name / Roll number placeholders **for Karunyaa to fill**; repo URL; commit SHA placeholder). Fill §6 with numbers from `out/metrics.json` and the environment (CPU, Python, seeds, durations). §8 from `docs/ai-audit-log.md`. Check: `python -c "print(len(open('SUBMISSION.md').read().split()))"` → ≤ 800.
- [ ] **Step 6:** Final checks: `pytest -q` all green; grep the repo for the excluded name (it lives only in the local `.git/hooks/pre-commit`, never in tracked files) → nothing; `git log --format='%an <%ae>'` → only KarunyaaLN.
- [ ] **Step 7:** Commit `docs: README, SUBMISSION, Docker one-command run`; push to `origin main` (user confirms before the push); record SHA for the submission.

---

### Stretch (only if all above is green before Sun 11:00 IST): Approach B regime switcher

Separate plan when reached: `agent/regime.py` classifying calm/trending/toxic from σ, |OFI| and α, mapping to `MMConfig` overrides; re-run Tasks 9–11 tests.
