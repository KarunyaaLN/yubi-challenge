# Likely questions in the technical defence

Short answers, each with where to look. Numbers live in `SUBMISSION.md` §6 so they are kept in one place.

## Strategy

**Why GLFT and not Avellaneda–Stoikov?**
Avellaneda–Stoikov needs a trading horizon T and its spread depends on time left; a market
maker that runs continuously has no natural T. The Guéant–Lehalle–Fernandez-Tapia asymptotic
solution is the stationary limit of the same control problem: no horizon, closed form, and it
uses the fill-intensity parameters A and κ that we estimate anyway. (`src/mm/agent/quoting.py`)

**Why not reinforcement learning?**
No venue data to train on, and a policy trained on our own simulator would learn the
simulator. A closed form has a handful of parameters, each estimated online and each
explainable; it cannot overfit a training set it never had. The trade-off is that it cannot
discover behaviour outside the model (for example, multi-level quoting rules).

**Where does γ come from?**
It is not fitted. It is chosen so that at the inventory cap the reservation-price shift equals
one full quoted spread: at the cap, our best quote on the adding side sits where the reducing
side would normally be. `gamma_from_budget` solves that by bisection (the gap is monotone in γ).

**How is toxicity estimated, and why that way?**
Each fill is marked out after 2 s. Adverse if the mid moved more than 1.5σ√τ against us,
favourable if it moved as much for us. Uninformed flow crosses both thresholds about equally
often; informed flow almost only the adverse one. So α = adverse share − favourable share,
weighted by fill size. The earlier one-sided count reported ~16% "toxicity" on pure noise.
α floors the half-spread at α × the average adverse move; above 0.6, only inventory-reducing
quotes remain. (`ToxicityPosterior` in `src/mm/agent/estimators.py`)

**Does the toxicity layer actually help?**
Answer from the 100-seed ablation in `SUBMISSION.md` §6, not from intuition: it helps against
rivals and in the tails, costs a little in calm solo markets, and its average gain is borderline.
Say that plainly.

**Why does every strategy lose money in the shared book?**
The shared book contains informed traders, a latency sniper and momentum traders, and four
market makers competing for the same uninformed flow. The spread is competed down while the
adverse flow is not shared out evenly: the makers at the touch take it. Ranking, not sign, is
the claim.

**What did you try that did not work?**
A second quote level (more fills, but most of the extra were adverse: lower PnL, higher
drawdown), a soft drawdown limit that goes reduce-only before the kill switch (helped on some
seeds and hurt on others, no net gain), and removing a learned drift from the markouts (no
measurable change). All measured on development seeds, never on the benchmark seeds.

## Risk and correctness

**What does the risk gate guarantee with orders in flight?**
The gate counts every order it has let through as if it will fill, until the exchange confirms
it is gone: position + all live buy quantity ≤ q_max (mirror for sells), including orders not
yet acknowledged and cancels not yet confirmed. Proved by a Hypothesis test over arbitrary
action sequences. (`src/mm/risk/gate.py`, `tests/test_risk.py`)

**Can a strategy bypass the gate?**
No. Strategies receive frozen copies of their live orders, and every action passes the gate,
including those of outside bots added with `--add`. There is a test that tries to mutate the
view to breach the cap.

**Why is the kill switch so loose (5,000 ticks)?**
Because a fired switch forces selling into the move. Tighter limits fired more often and
lowered both mean and worst-case PnL on development runs; the position cap is the real control,
the kill switch the last resort. (`src/mm/risk/limits.py`)

**How do you know the simulator is deterministic?**
One event heap with sequence-number tie-breaks, per-participant latency as scheduling delay,
integer prices and sub-tick cash. Same seed → identical fill-log hash (tested). A drift test
pins a small benchmark so that a strategy regression fails CI. (`tests/test_benchmark_drift.py`)

**What breaks first at scale?**
Per-participant market-data fan-out and the single-threaded event loop. Batch market data per
tick, share one book view, shard by instrument; the book and matching are the candidates for a
compiled rewrite.

## Honesty checks to expect

- "These seeds were chosen to look good": benchmark seeds start at 1000 and were never used
  while developing; development used seeds below 200.
- "PnL marked to a value the agent cannot see": yes, PnL is marked to the simulator's true
  value for evaluation only; drawdown and the kill switch use the mid the agent sees.
