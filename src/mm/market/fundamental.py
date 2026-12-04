"""Latent "true value": jump-diffusion whose regime is drawn per run from wide ranges.

Nothing downstream sees these parameters, so the strategy cannot be tuned to them.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# sigma: ticks/sqrt(s); jump_rate: 1/s; jump_std: ticks; drift: |ticks/s| (sign random)
PRESETS: dict[str, dict[str, tuple[float, float]]] = {
    "calm": {"sigma": (0.3, 0.8), "jump_rate": (0.0, 0.005), "jump_std": (2.0, 5.0), "drift": (0.0, 0.05)},
    "volatile": {"sigma": (2.0, 4.0), "jump_rate": (0.02, 0.05), "jump_std": (8.0, 20.0), "drift": (0.0, 0.2)},
    "toxic": {"sigma": (0.8, 1.5), "jump_rate": (0.01, 0.03), "jump_std": (5.0, 12.0), "drift": (0.0, 0.1)},
    "trending": {"sigma": (0.5, 1.2), "jump_rate": (0.0, 0.01), "jump_std": (3.0, 8.0), "drift": (0.3, 1.0)},
    "flash_crash": {"sigma": (0.8, 1.5), "jump_rate": (0.0, 0.01), "jump_std": (3.0, 8.0), "drift": (0.0, 0.1)},
    "thin": {"sigma": (0.8, 1.5), "jump_rate": (0.005, 0.02), "jump_std": (5.0, 12.0), "drift": (0.0, 0.1)},
}


@dataclass(frozen=True)
class RegimeParams:
    sigma: float
    jump_rate: float
    jump_std: float
    drift: float
    crash: bool = False


def sample_regime(rng: np.random.Generator, preset: str) -> RegimeParams:
    drawn = {name: float(rng.uniform(lo, hi)) for name, (lo, hi) in PRESETS[preset].items()}
    drawn["drift"] *= float(rng.choice([-1.0, 1.0]))
    return RegimeParams(**drawn, crash=preset == "flash_crash")


@dataclass
class FundamentalPath:
    values: np.ndarray
    dt_ns: int
    jump_times_ns: list[int]

    @classmethod
    def generate(
        cls,
        rng: np.random.Generator,
        params: RegimeParams,
        start_tick: float,
        duration_ns: int,
        dt_ns: int = 10_000_000,
    ) -> "FundamentalPath":
        n = duration_ns // dt_ns
        dt = dt_ns / 1e9
        steps = params.drift * dt + params.sigma * np.sqrt(dt) * rng.standard_normal(n)
        jumped = rng.random(n) < params.jump_rate * dt
        steps[jumped] += params.jump_std * rng.standard_normal(int(jumped.sum()))
        if params.crash:  # one large downward gap in the middle third of the run
            at = int(rng.integers(n // 3, 2 * n // 3))
            steps[at] -= float(rng.uniform(30.0, 60.0))
            jumped[at] = True
        values = np.maximum(start_tick + np.concatenate([[0.0], np.cumsum(steps)]), 1.0)
        jump_times = [int((i + 1) * dt_ns) for i in np.flatnonzero(jumped)]
        return cls(values, dt_ns, jump_times)

    def value_at(self, t_ns: int) -> float:
        return float(self.values[min(max(t_ns, 0) // self.dt_ns, len(self.values) - 1)])
