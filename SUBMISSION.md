# Problem 3 – Adversarial Market-Making Agent

**Candidate Name:** [Full Name]
**Institution & Roll Identifier:** [College Name | Roll Number]
**GitHub Repository Link:** https://github.com/KarunyaaLN/yubi-challenge
**Target Commit Hash:** [SHA sent to the campus coordinator]

## 1. Problem Definition
A market maker earns the spread but loses to counterparties who know more (adverse selection) and accumulates inventory when flow is one-sided. The agent must quote profitably, stay within hard risk limits and cope with opponents it has never seen.

## 2. Solution Approach with Use Case
1. The user runs one command; tests prove the invariants.
2. Six market regimes are simulated, with parameters drawn per seed.
3. Our agent and three baselines trade solo and head-to-head.
4. The user reads one HTML report.

**Trade-offs:** closed-form inventory control plus Bayesian toxicity estimation over reinforcement learning: explainable, no training data, less overfitting risk. Own simulator, since no venue API was supplied; the strategy sits behind an adapter.

## 3. User Interface Design
CLI (`run`, `bench`, `tournament`, `all`) and a self-contained `report.html`: leaderboard, PnL by regime with 95% intervals, inventory path, markouts, toxicity calibration.

## 4. System Architecture & Technical Approach
**Formulation (GLFT).** Fills arrive at λ(δ)=A·e^(−κδ). With inventory q in quote units, c1=ln(1+γ/κ)/γ and c2=√(σ²γ/(2Aκ)·(1+γ/κ)^(1+κ/γ)). Half-spread is c1+c2/2 around fair value shifted by −q·c2. γ is derived from the inventory budget: at the cap, the shift equals one full spread.

**Adverse selection.** A fill is adverse if the mid moves against it by more than σ√τ within τ=1 s. A Beta posterior α, decaying per fill and over time, floors the half-spread at α × mean adverse move; above 0.6 only inventory-reducing quotes remain.

**Components.** Fair value is microprice plus a learned order-flow-imbalance term. Order book: dict of FIFO deques plus a sorted price list (O(1) best price and order cancel; adding or removing a price level is O(levels), small here). Heap-based event clock with sequence tie-breaks gives determinism. Integer ticks and sub-ticks make accounting exact. Python and numpy suffice for the run budget.

## 5. Invariants, Concurrency & Edge Conditions
- Position plus all live buy quantity never exceeds the cap (mirror for sells), counting in-flight orders and unconfirmed cancels.
- Own quotes never cross; price band, rate limit, drawdown kill switch (flatten only).
- No over-fills, uncrossed book, zero-sum ledger, identical fill-log hash per seed.
- Concurrency is modelled as per-participant latency in one deterministic event queue.
- Tested adversaries: latency sniper, 90% informed flow, flash crash, thin/empty book, penny-jumping rival, random malicious strategy (Hypothesis).

## 6. Empirical Benchmarks
`python -m mm bench --seeds 20 --duration 60`; i7-1255U, Windows 11, Python 3.11; seeds from 1000, unused in development. PnL in ticks, marked to true value.

**Solo, mean over six regimes**

| Strategy | PnL | Max drawdown | Peak inventory | Trending PnL |
|---|---|---|---|---|
| Ours | 955 | 192 | 21 | 1097 |
| No toxicity/OFI | 973 | 233 | 24 | 1019 |
| Penny jumper | 885 | 466 | 43 | 408 |
| Fixed spread | 862 | 473 | 43 | 245 |

**Head-to-head, one book** (mean, 95% CI): no-toxicity −45 (−84, −6); ours −74 (−106, −41); fixed −355 (−518, −191); penny −450 (−625, −275).

Engine: ~55k events/s; strategy decision latency p50 10 µs, p99 53 µs (strategy only, excluding gate and adapter). Sharpe and drawdown are marked to the exchange mid; PnL to true value.

**Honest reading:** the GLFT agents have under half the drawdown and inventory of the baselines and beat them on solo average, mostly in trending and thin markets. Simple baselines still earn more in calm, toxic and flash-crash solo runs. Ours has the lowest drawdown, but the toxicity/OFI layer does not raise PnL: the plain GLFT ablation is slightly ahead solo and head-to-head, and α tracks the true informed share only weakly. Four makers sharing the flow all lose on average.

## 7. Trade-Offs & Scalability Limits
- Python favours clarity over latency; the book and matching are the candidates for Rust.
- Strong inventory aversion lowers variance but forgoes volume.
- At 10× load, per-participant event fan-out and the single-threaded loop dominate: batch market data per tick, share one book view, shard by instrument.
- Order tracker sums are O(n) in live orders; fine at two quotes, needs running totals for ladders.
- Simulator results do not imply real-market profit.

## 8. AI Assistance Audit Log
**Tools:** Claude Code (design, code, tests, review).

**Flaws caught and fixed** (full list in `docs/ai-audit-log.md`):
1. The design wrote Avellaneda–Stoikov formulas while claiming GLFT; replaced with the real closed form.
2. Toxicity decayed only per fill, so a withdrawn agent could never return; added time decay.
3. The fill-intensity fit let nearly empty distance buckets pin κ to its prior; excluded them, with a regression test.
4. A test claiming we beat the fixed spread passed only on lucky seeds; replaced it with claims that held on unseen seeds.
