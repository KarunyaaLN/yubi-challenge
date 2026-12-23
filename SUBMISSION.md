# Problem 3 – Adversarial Market-Making Agent

**Candidate Name:** Karunyaa LN
**Institution & Roll Identifier:** Vellore Institute of Technology, Chennai | 23BCE1197
**GitHub Repository Link:** https://github.com/KarunyaaLN/yubi-challenge
**Target Commit Hash:** as sent to the campus coordinator

## 1. Problem Definition
A market maker earns the spread but loses to counterparties who know more (adverse selection) and accumulates inventory when flow is one-sided. The agent must quote profitably, stay within hard risk limits and cope with opponents it has never seen.

## 2. Solution Approach with Use Case
1. The user runs one command; tests prove the invariants.
2. Six market regimes are simulated, with parameters drawn per seed.
3. Our agent and three baselines trade solo and head-to-head.
4. The user reads the report and watches the replay.

**Trade-offs:** closed-form inventory control plus Bayesian toxicity estimation over reinforcement learning: explainable, no training data, less overfitting risk. Own simulator, since no venue API was supplied; the strategy sits behind an adapter.

## 3. User Interface Design
CLI (`run`, `bench`, `tournament`, `all`) plus two offline pages. `replay.html`: play or scrub any regime to watch true value, our quotes and fills, inventory, toxicity and PnL, with an event log. `report.html`: leaderboard, ablation and hover charts.

## 4. System Architecture & Technical Approach
**Formulation (GLFT).** Fills arrive at λ(δ)=A·e^(−κδ). With inventory q in quote units, c1=ln(1+γ/κ)/γ and c2=√(σ²γ/(2Aκ)·(1+γ/κ)^(1+κ/γ)). Half-spread is c1+c2/2 around fair value shifted by −q·c2. γ is derived from the inventory budget: at the cap, the shift equals one full spread.

**Adverse selection.** After τ=2 s a fill is adverse if the mid moved against it by more than 1.5σ√τ, favourable if as much for it. α, the size-weighted adverse minus favourable share, nets out symmetric noise and floors the half-spread at α × mean adverse move; above 0.6 only inventory-reducing quotes remain.

**Components.** Fair value is microprice plus a learned order-flow-imbalance term. Order book: dict of FIFO deques plus a sorted price list (O(1) best price and cancel; adding or removing a level is O(levels)). Heap-based event clock with sequence tie-breaks gives determinism. Integer ticks and sub-ticks make accounting exact.

## 5. Invariants, Concurrency & Edge Conditions
- Position plus all live buy quantity never exceeds the cap (mirror for sells), counting in-flight orders and unconfirmed cancels.
- Own quotes never cross each other or fair value; price band, rate limit, drawdown kill switch (flatten only).
- No over-fills, uncrossed book, zero-sum ledger, identical fill-log hash per seed.
- Concurrency is modelled as per-participant latency in one deterministic event queue.
- Tested adversaries: latency sniper, 90% informed flow, flash crash, thin/empty book, penny-jumping rival, random malicious strategy (Hypothesis).

## 6. Empirical Benchmarks
`python -m mm bench --seeds 100 --duration 60`; i7-1255U, Windows 11, Python 3.11; seeds from 1000, unused in development. PnL in ticks, marked to true value.

**Solo, mean over six regimes**

| Strategy | PnL | Max drawdown | Peak inventory | Trending PnL |
|---|---|---|---|---|
| Ours | 953 | 196 | 22 | 1074 |
| No toxicity/OFI | 973 | 217 | 24 | 1074 |
| Penny jumper | 888 | 466 | 44 | 387 |
| Fixed spread | 781 | 512 | 45 | 231 |

**Head-to-head, one book** (mean, 95% CI): ours −84 (−121, −48); no-toxicity −95 (−130, −60); fixed −380 (−497, −263); penny −464 (−541, −387).

**Paired ablation** (identical seeds, each version vs fixed and penny bots): ours − no-toxicity = +32 (−2, +65), worst-5% average −694 vs −1044. Solo: −20 (−50, +10).

Engine: 43–88k events/s; decision latency p50 3–5 µs, p99 37–115 µs. Drawdown marked to mid.

**Honest reading:** the GLFT agents have under half the baselines' drawdown and inventory and lead head-to-head, ours narrowly. Baselines earn more solo except in trending and thin markets. The toxicity layer cuts tail losses against rivals; its average gain is borderline and it costs a little solo. α tracks the true informed share (rank correlation 0.35, was 0.18).

## 7. Trade-Offs & Scalability Limits
- Python favours clarity over latency; the book and matching are the candidates for Rust.
- Strong inventory aversion lowers variance but forgoes volume.
- At 10× load, per-participant event fan-out and the single-threaded loop dominate: batch market data per tick, share one book view, shard by instrument.

## 8. AI Assistance Audit Log
**Tools:** Claude Code (design, code, tests, review).

**Flaws caught and fixed** (full list in `docs/ai-audit-log.md`):
1. The design wrote Avellaneda–Stoikov formulas while claiming GLFT; replaced with the real closed form.
2. Toxicity decayed only per fill, so a withdrawn agent could never return; added time decay.
3. Nearly empty distance buckets pinned the fitted κ to its prior; excluded them.
4. A test claiming we beat the fixed spread passed only on lucky seeds; replaced it with claims that held on unseen seeds.
