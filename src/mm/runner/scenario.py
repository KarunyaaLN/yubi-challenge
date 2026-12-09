"""Scenario configuration and a single deterministic simulation run."""
from __future__ import annotations

import hashlib
import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import astuple, dataclass, field, replace
from pathlib import Path

import numpy as np

from mm.accounting.ledger import Ledger
from mm.agent.interface import SimAdapter
from mm.core.types import BookTop, Fill
from mm.exchange.engine import Exchange, FeeSchedule
from mm.market.fundamental import FundamentalPath, RegimeParams, sample_regime
from mm.market.participants import (
    BackgroundLP, InformedTrader, LatencySniper, MomentumTrader, NoiseTrader, SimContext,
)
from mm.risk.gate import RiskGate
from mm.risk.limits import RiskLimits
from mm.sim.clock import Clock

START_TICK = 10_000.0

# kind -> (class, entry latency in ns). The sniper is deliberately faster than any agent.
KINDS = {
    "noise": (NoiseTrader, 2_000_000),
    "informed": (InformedTrader, 1_500_000),
    "momentum": (MomentumTrader, 2_000_000),
    "sniper": (LatencySniper, 100),
    "lp": (BackgroundLP, 500_000),
}

_BASE_COUNTS = {"noise": 4, "informed": 1, "momentum": 1, "sniper": 1, "lp": 1}
_COUNT_OVERRIDES = {
    "calm": {},
    "volatile": {"momentum": 2},
    "toxic": {"noise": 2, "informed": 4},
    "trending": {"momentum": 3},
    "flash_crash": {},
    "thin": {"noise": 2},
}


@dataclass(frozen=True)
class ScenarioConfig:
    seed: int
    preset: str
    duration_s: float
    counts: dict[str, int]
    fees: FeeSchedule = field(default_factory=FeeSchedule)
    risk: RiskLimits = field(default_factory=RiskLimits)
    mm_latency_ns: int = 1_000_000
    lp_levels: int = 5
    lp_size: int = 5


def preset_config(preset: str, seed: int = 0, duration_s: float = 120.0) -> ScenarioConfig:
    depth = {"lp_levels": 2, "lp_size": 1} if preset == "thin" else {}
    return ScenarioConfig(
        seed, preset, duration_s, {**_BASE_COUNTS, **_COUNT_OVERRIDES[preset]}, **depth
    )


def load_scenario(path: Path) -> ScenarioConfig:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    base = preset_config(data["preset"], data.get("seed", 0), data.get("duration_s", 120.0))
    return replace(
        base,
        counts={**base.counts, **data.get("counts", {})},
        fees=FeeSchedule(**data.get("fees", {})),
        risk=RiskLimits(**data.get("risk", {})),
        mm_latency_ns=data.get("mm_latency_ns", base.mm_latency_ns),
        lp_levels=data.get("lp_levels", base.lp_levels),
        lp_size=data.get("lp_size", base.lp_size),
    )


@dataclass
class RunResult:
    cfg: ScenarioConfig
    regime: RegimeParams
    fills: list[Fill]
    ledger: Ledger
    mids: list[tuple[int, float]]
    fundamental: FundamentalPath
    kinds: dict[str, str]
    quotes: dict[str, list[tuple[int, int | None, int | None]]] = field(default_factory=dict)
    gate_stats: dict[str, Counter] = field(default_factory=dict)
    killed: dict[str, bool] = field(default_factory=dict)
    killed_ns: dict[str, int | None] = field(default_factory=dict)
    decision_ns: dict[str, list[int]] = field(default_factory=dict)
    submitted: dict[str, int] = field(default_factory=dict)
    journal: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    alpha: dict[str, list[float]] = field(default_factory=dict)
    tops_total: int = 0
    tops_two_sided: int = 0
    events: int = 0
    fill_log_hash: str = ""


@dataclass
class Simulation:
    """A built scenario that can be advanced step by step (live views) or run to the end."""

    cfg: ScenarioConfig
    clock: Clock
    exchange: Exchange
    result: RunResult
    participants: list
    adapters: list
    duration_ns: int

    @property
    def now_ns(self) -> int:
        return self.clock.now_ns

    @property
    def done(self) -> bool:
        return self.clock.now_ns >= self.duration_ns

    def run_until(self, t_ns: int) -> None:
        self.clock.run_until(min(t_ns, self.duration_ns))

    def finish(self) -> RunResult:
        """Collect per-agent statistics and the fill-log hash. Call once, at the end."""
        result = self.result
        for adapter in self.adapters:
            result.quotes[adapter.pid] = adapter.quotes
            result.gate_stats[adapter.pid] = adapter.gate.rejections
            result.killed[adapter.pid] = adapter.gate.killed
            result.killed_ns[adapter.pid] = adapter.gate.killed_ns
            result.decision_ns[adapter.pid] = adapter.decision_ns
            result.submitted[adapter.pid] = adapter.submitted_qty
            result.alpha[adapter.pid] = adapter.alpha_samples
            result.journal[adapter.pid] = list(getattr(adapter.strategy, "journal", []))
        result.events = self.clock.events_processed
        digest = hashlib.sha256()
        for fill in result.fills:
            digest.update(repr(astuple(fill)).encode())
        result.fill_log_hash = digest.hexdigest()
        return result


def build_scenario(cfg: ScenarioConfig, strategies: dict[str, Callable]) -> Simulation:
    """Assemble one scenario without running it. `strategies` maps participant id -> factory."""
    duration_ns = int(cfg.duration_s * 1e9)
    # Independent child streams in a fixed order: same seed => identical run.
    regime_ss, path_ss, flow_ss = np.random.SeedSequence(cfg.seed).spawn(3)
    regime = sample_regime(np.random.default_rng(regime_ss), cfg.preset)
    fundamental = FundamentalPath.generate(
        np.random.default_rng(path_ss), regime, START_TICK, duration_ns
    )

    clock = Clock()
    exchange = Exchange(clock, cfg.fees)
    ledger = Ledger(cfg.fees)
    result = RunResult(cfg, regime, [], ledger, [], fundamental, {})
    exchange.add_fill_listener(ledger.on_fill)
    exchange.add_fill_listener(result.fills.append)

    def on_top(top: BookTop) -> None:
        result.tops_total += 1
        if top.best_bid is not None and top.best_ask is not None:
            result.tops_two_sided += 1
            result.mids.append((top.ts_ns, (top.best_bid + top.best_ask) / 2))

    exchange.add_top_listener(on_top)

    ctx = SimContext(clock, exchange, fundamental, duration_ns)
    total = sum(cfg.counts.values())
    streams = iter(flow_ss.spawn(total))
    participants = []
    for kind, (cls, latency_ns) in KINDS.items():
        for i in range(cfg.counts.get(kind, 0)):
            pid = f"{kind}{i}"
            extra = {"levels": cfg.lp_levels, "size": cfg.lp_size} if kind == "lp" else {}
            participant = cls(pid, latency_ns, np.random.default_rng(next(streams)), **extra)
            participant.start(ctx)
            participants.append(participant)
            result.kinds[pid] = kind

    adapters = []
    for pid, factory in strategies.items():
        adapters.append(SimAdapter(
            pid, exchange, ledger, factory(cfg.risk), RiskGate(cfg.risk), clock,
            latency_ns=cfg.mm_latency_ns, end_ns=duration_ns,
        ))
        result.kinds[pid] = "mm"
    return Simulation(cfg, clock, exchange, result, participants, adapters, duration_ns)


def run_scenario(cfg: ScenarioConfig, strategies: dict[str, Callable]) -> RunResult:
    """Run one scenario to the end. `strategies` maps participant id -> factory."""
    sim = build_scenario(cfg, strategies)
    sim.run_until(sim.duration_ns)
    return sim.finish()
