"""Per-agent performance and adverse-selection metrics. PnL is marked to the true value."""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from mm.core.types import SUBTICKS_PER_TICK
from mm.runner.scenario import RunResult

MARKOUT_HORIZONS = {"100ms": 100_000_000, "1s": 1_000_000_000, "10s": 10_000_000_000}
_T95 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179,
        2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064,
        2.060, 2.056, 2.052, 2.048, 2.045, 2.042]


@dataclass(frozen=True)
class Metrics:
    pnl_ticks: float
    sharpe: float              # per-hour, from 1 s PnL increments
    max_drawdown_ticks: float
    inv_mean: float
    inv_std: float
    inv_max_abs: int
    fill_ratio: float          # lots filled / lots submitted
    lots: int
    spread_captured_ticks: float
    markouts: dict[str, float]
    adverse_cost_ticks: float  # (capture - 1s markout) * lots
    alpha_pred_mean: float | None
    informed_share_true: float
    gate_rejections: dict[str, int]


def max_drawdown(series: Sequence[float]) -> float:
    peak, worst = -math.inf, 0.0
    for value in series:
        peak = max(peak, value)
        worst = max(worst, peak - value)
    return worst


def mean_ci(xs: Sequence[float]) -> tuple[float, float, float]:
    """Mean and 95% t-interval."""
    n = len(xs)
    mean = sum(xs) / n
    if n < 2:
        return mean, mean, mean
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    t = _T95[n - 2] if n - 2 < len(_T95) else 1.96
    half = t * math.sqrt(var / n)
    return mean, mean - half, mean + half


def latency_percentiles(samples_ns: Sequence[int]) -> dict[str, float]:
    if not samples_ns:
        return {"p50_us": 0.0, "p99_us": 0.0}
    p50, p99 = np.percentile(samples_ns, [50, 99])
    return {"p50_us": float(p50) / 1000, "p99_us": float(p99) / 1000}


class MidSeries:
    def __init__(self, mids: list[tuple[int, float]], fallback: float) -> None:
        self.times = [t for t, _ in mids]
        self.values = [m for _, m in mids]
        self.fallback = fallback

    def before(self, t_ns: int) -> float:
        i = bisect_left(self.times, t_ns)
        return self.values[i - 1] if i else self.fallback

    def at(self, t_ns: int) -> float:
        i = bisect_right(self.times, t_ns)
        return self.values[i - 1] if i else self.fallback


def own_fills(result: RunResult, pid: str):
    """Yield (fill, signed side from pid's point of view, counterparty)."""
    for f in result.fills:
        if f.taker_id == pid:
            yield f, int(f.taker_side), f.maker_id
        elif f.maker_id == pid:
            yield f, -int(f.taker_side), f.taker_id


def inventory_path(result: RunResult, pid: str) -> list[tuple[int, int]]:
    position, path = 0, [(0, 0)]
    for f, side, _ in own_fills(result, pid):
        position += side * f.qty
        path.append((f.ts_ns, position))
    return path


def compute_metrics(result: RunResult, pid: str, interval_ns: int = 1_000_000_000) -> Metrics:
    duration_ns = int(result.cfg.duration_s * 1e9)
    final_value = result.fundamental.value_at(duration_ns)
    mids = MidSeries(result.mids, result.fundamental.value_at(0))
    fills = list(own_fills(result, pid))

    capture = lots = informed = 0
    marks = dict.fromkeys(MARKOUT_HORIZONS, 0.0)
    for f, side, other in fills:
        before = mids.before(f.ts_ns)
        capture += side * (before - f.price) * f.qty
        for name, horizon in MARKOUT_HORIZONS.items():
            marks[name] += side * (mids.at(f.ts_ns + horizon) - f.price) * f.qty
        lots += f.qty
        informed += result.kinds.get(other) in ("informed", "sniper")

    # PnL and inventory sampled on a fixed grid
    cash_ticks, position, i = 0.0, 0, 0
    pnl_series, inventory = [0.0], []
    fee_rate = result.cfg.fees
    for t in range(interval_ns, duration_ns + 1, interval_ns):
        while i < len(fills) and fills[i][0].ts_ns <= t:
            f, side, _ = fills[i]
            fee = fee_rate.taker_subticks if f.taker_id == pid else fee_rate.maker_subticks
            cash_ticks -= side * f.price * f.qty + fee * f.qty / SUBTICKS_PER_TICK
            position += side * f.qty
            i += 1
        pnl_series.append(cash_ticks + position * mids.at(t))
        inventory.append(position)
    steps = np.diff(pnl_series)
    sharpe = 0.0
    if len(steps) > 1 and steps.std() > 0:
        sharpe = float(steps.mean() / steps.std() * math.sqrt(3600e9 / interval_ns))

    per_lot = {name: total / lots if lots else 0.0 for name, total in marks.items()}
    captured = capture / lots if lots else 0.0
    submitted = result.submitted.get(pid, 0)
    alphas = result.alpha.get(pid)
    path = [p for _, p in inventory_path(result, pid)]
    return Metrics(
        pnl_ticks=result.ledger.pnl(pid, final_value) / SUBTICKS_PER_TICK,
        sharpe=sharpe,
        max_drawdown_ticks=max_drawdown(pnl_series),
        inv_mean=float(np.mean(inventory)) if inventory else 0.0,
        inv_std=float(np.std(inventory)) if inventory else 0.0,
        inv_max_abs=max(abs(p) for p in path),
        fill_ratio=lots / submitted if submitted else 0.0,
        lots=lots,
        spread_captured_ticks=captured,
        markouts=per_lot,
        adverse_cost_ticks=(captured - per_lot["1s"]) * lots,
        alpha_pred_mean=float(np.mean(alphas)) if alphas else None,
        informed_share_true=informed / len(fills) if fills else 0.0,
        gate_rejections={str(k): v for k, v in result.gate_stats.get(pid, {}).items()},
    )
