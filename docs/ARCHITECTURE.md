# Architecture

How the simulator, the agent and the risk layer fit together, following one order from the
strategy's decision to the ledger. Read this before changing anything under `src/mm/`; the rules
it relies on are listed in [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Units

| Quantity | Unit | Type |
|---|---|---|
| Price | tick | `int` (must be > 0) |
| Quantity, position | lot | `int` |
| Cash, fees, PnL in the ledger | sub-tick (100 per tick) | `int` |
| Time | nanosecond of simulated time | `int` |
| Volatility σ | ticks per √second | `float` (estimators only) |

Floats appear only in estimators, quoting maths and analytics. Everything that moves money is
an integer, so `Σ position = 0` and `Σ cash + exchange fees = 0` hold exactly after every fill.

## The event loop

Everything runs on one discrete-event clock (`src/mm/sim/clock.py`): a heap of
`(time_ns, sequence, callback)`. The sequence number breaks ties in scheduling order, so two
events at the same nanosecond always run in the same order. There are no threads; "concurrency"
is modelled as latency, i.e. how far in the future a callback is scheduled.

A run (`src/mm/runner/scenario.py::run_scenario`) is built from one seed:

1. `SeedSequence(seed).spawn(3)` gives three independent streams: the regime parameters, the
   true-value path, and the traders' order flow (split again, one stream per trader, in the
   fixed order of `KINDS`).
2. The true value is generated up front at 10 ms steps (`market/fundamental.py`), floored at 1 tick.
   Informed traders read it ahead of time; the sniper is scheduled at its jump times.
3. Background traders and our strategy (through a `SimAdapter`) register with the exchange, then
   the clock runs to the end of the scenario.

Same seed → same callbacks in the same order → the same fill log, which
`tests/test_scenario.py` checks with a SHA-256 hash.

## Life of an order

```mermaid
sequenceDiagram
    participant S as Strategy (MarketMaker)
    participant A as SimAdapter
    participant G as RiskGate
    participant X as Exchange
    participant B as OrderBook
    participant L as Ledger
    Note over A,S: timer every 100 ms, or a market event arrives
    A->>S: on_event / on_timer(MarketState)
    S-->>A: [CancelOrder, PlaceOrder, ...]
    A->>G: filter(actions, position, pnl, ref_mid, tracker)
    G-->>A: approved actions (rejected or shrunk, never enlarged)
    A->>X: send(action) — order id assigned now
    Note over X: applied at now + our latency (1 ms)
    X->>B: submit(order) — price-time matching
    B-->>X: fills, resting remainder, self-trade cancels
    X->>L: on_fill (immediately, exchange side)
    X-->>A: Accepted / Filled / Cancelled / BookTop (each after our latency)
    A->>A: update tracker, position and cash from the events it received
```

Step by step:

1. **Decide.** Every 100 ms (`MMConfig.timer_ns`), and whenever the external mid moves a tick or
   more, the strategy gets a `MarketState`: best bid/ask and sizes *excluding our own orders*, a
   reference mid, our position and PnL, and read-only copies of our live orders. It returns
   actions; it cannot send anything itself.
2. **Check.** `RiskGate.filter` (`src/mm/risk/gate.py`) first updates the drawdown kill switch
   (and prepends `CancelAll` if it fires). Cancels always pass. Each new order is checked in this
   order: positive quantity and price; size ≤ 10 lots; open orders < 10; rate-limit token
   available; a reference price exists; within 50 ticks of it; does not cross our own resting
   quote (orders already being cancelled don't count); and finally worst-case position.
   Worst-case position assumes every open order on that side fills, including orders still in
   flight; an order that would exceed the 50-lot cap is shrunk to fit or refused. After the kill
   switch, only orders that reduce |position| (never reverse it) pass.
3. **Send.** `Exchange.send` assigns the order id at once and schedules the action at
   `now + latency`. The `OrderTracker` records the order as live immediately, so the next check
   already counts it.
4. **Match.** `OrderBook.submit` matches against the opposite side best price first, earliest
   order first at each price, filling at the resting order's price. An incoming order that would
   trade with its owner's own resting order cancels that resting order instead (self-trade
   prevention). Post-only orders that would cross are rejected; IOC remainders are cancelled.
5. **Account.** Each fill goes straight to the `Ledger` (exchange-side truth). Events go to each
   participant after *its own* latency: the owner gets `Accepted`, `Filled`, `Cancelled` or
   `Rejected`; every subscribed participant (the agents under test) gets `TradePrint` and `BookTop`
   (top 5 levels, published only when they change). Background traders read the book directly.
6. **Learn.** The adapter updates position and cash only from `Filled` events it has received, so
   the strategy never knows about a fill earlier than it would in reality. The strategy updates
   its estimators: volatility, fill intensity, order-flow imbalance, toxicity.

## Why the strategy can't cheat

| Possible shortcut | What prevents it |
|---|---|
| Reading the true value | The strategy is never given the value path; `MarketState` has no field for it (only background traders and the post-run analytics use it) |
| Seeing fills early | Position comes from received `Filled` events, not the exchange ledger |
| Treating its own quotes as the market | `MarketState` best prices exclude our accepted orders; our own trades are ignored as reference prices |
| Quoting on stale information forever | The reference price expires after 5 s without an external two-sided book or trade (`REFERENCE_TTL_NS`) |
| Editing the risk tracker | Strategies receive frozen `OrderView` copies, rebuilt only when an order changes |
| Bypassing the gate | Only `SimAdapter.submit` calls `Exchange.send` for the agent, and it always filters first |

## Data structures

| Component | Structure | Cost |
|---|---|---|
| Order book side | `dict[price → deque[entry]]` plus a sorted list of live prices | best price O(1); cancel O(1) by zeroing the entry (dead entries skipped later); new price level O(levels) |
| Order index | `dict[order_id → entry]`, and per owner | lookup and cancel O(1) |
| Event clock | binary heap of `(time_ns, seq, callback)` | push and pop O(log n) |
| Ledger | per-participant integers, average-cost realised PnL | O(1) per fill |
| Order tracker | `dict[order_id → LiveOrder]` + cached frozen views | views rebuilt only on change |
| Estimators | EWMA variance; decayed per-distance fill counts; decayed Beta counts | O(1) per update (fill fit over ≤ 51 buckets) |

## Where the time goes

At 4 agents in one book, a run processes roughly 45–90 thousand events per second on a laptop
(depending on power mode). The largest costs are event fan-out (every book change is delivered to
every participant) and Python call overhead in the adapter and gate. At 10× the load, the plan is to
batch market data per tick, share one book snapshot across participants, shard by instrument, and
move the order book and matching into a compiled language.

## Where to start reading

1. `src/mm/core/types.py`: every order, fill, action and event type.
2. `src/mm/agent/interface.py`: what a strategy sees and how its actions reach the exchange.
3. `src/mm/agent/market_maker.py` and `quoting.py`: the strategy.
4. `src/mm/risk/gate.py`: the guarantees.
5. `src/mm/runner/scenario.py`: how a run is assembled.
