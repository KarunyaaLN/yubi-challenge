"""Benchmark sweeps (each strategy alone) and tournament mode (all in one book)."""
from __future__ import annotations

from dataclasses import dataclass, field

from mm.agent.baselines import STRATEGIES
from mm.analytics.metrics import Metrics, compute_metrics, inventory_path, mean_ci
from mm.runner.scenario import preset_config, run_scenario


@dataclass
class SweepResult:
    presets: list[str]
    seeds: list[int]
    duration_s: float
    table: dict[str, dict[str, list[Metrics]]]  # strategy -> preset -> per seed
    inventory_example: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    decision_ns: list[int] = field(default_factory=list)
    events: int = 0


@dataclass
class TournamentResult:
    presets: list[str]
    seeds: list[int]
    duration_s: float
    scores: dict[str, list[Metrics]]  # strategy -> one entry per (preset, seed)


def run_sweep(presets, seeds, duration_s, strategy_keys, example_preset="trending") -> SweepResult:
    """Each strategy trades alone, on identical seeds."""
    out = SweepResult(list(presets), list(seeds), duration_s,
                      {k: {p: [] for p in presets} for k in strategy_keys})
    example = example_preset if example_preset in presets else presets[0]
    for preset in presets:
        for seed in seeds:
            cfg = preset_config(preset, seed=seed, duration_s=duration_s)
            for key in strategy_keys:
                result = run_scenario(cfg, {key: STRATEGIES[key]})
                out.table[key][preset].append(compute_metrics(result, key))
                out.events += result.events
                if key == "glft_tox":
                    out.decision_ns += result.decision_ns[key]
                if preset == example and seed == seeds[0]:
                    out.inventory_example[key] = inventory_path(result, key)
    return out


def run_tournament(presets, seeds, duration_s, strategy_keys) -> TournamentResult:
    """All strategies compete in the same book."""
    out = TournamentResult(list(presets), list(seeds), duration_s, {k: [] for k in strategy_keys})
    for preset in presets:
        for seed in seeds:
            cfg = preset_config(preset, seed=seed, duration_s=duration_s)
            result = run_scenario(cfg, {k: STRATEGIES[k] for k in strategy_keys})
            for key in strategy_keys:
                out.scores[key].append(compute_metrics(result, key))
    return out


def leaderboard(tour: TournamentResult) -> list[dict]:
    rows = []
    for key, metrics in tour.scores.items():
        mean, lo, hi = mean_ci([m.pnl_ticks for m in metrics])
        rows.append({
            "strategy": key, "mean_pnl": mean, "ci_low": lo, "ci_high": hi,
            "mean_sharpe": sum(m.sharpe for m in metrics) / len(metrics),
            "mean_abs_inventory_max": sum(m.inv_max_abs for m in metrics) / len(metrics),
        })
    return sorted(rows, key=lambda r: -r["mean_pnl"])


def run_ablation(presets, seeds, duration_s, a: str, b: str, rivals=("fixed", "penny")):
    """Paired comparison of two strategies on identical seeds: alone, and each one against
    the same rivals (never both in one book, so they do not share flow)."""
    out = {"solo": [], "vs_rivals": []}
    for preset in presets:
        for seed in seeds:
            cfg = preset_config(preset, seed=seed, duration_s=duration_s)
            final_ns = int(duration_s * 1e9)
            for mode, extra in (("solo", ()), ("vs_rivals", rivals)):
                pnl = []
                for key in (a, b):
                    strategies = {key: STRATEGIES[key], **{r: STRATEGIES[r] for r in extra}}
                    result = run_scenario(cfg, strategies)
                    pnl.append(result.ledger.pnl(key, result.fundamental.value_at(final_ns)) / 100)
                out[mode].append((preset, seed, pnl[0], pnl[1]))
    return out


def paired_summary(a: list[float], b: list[float]) -> dict:
    """Mean paired difference a-b with a 95% interval, win rate, and the average of each
    side's worst 5% of runs (the tail a tournament punishes)."""
    diffs = [x - y for x, y in zip(a, b)]
    mean, lo, hi = mean_ci(diffs)
    tail = max(1, len(a) // 20)
    return {
        "mean_diff": mean, "ci_low": lo, "ci_high": hi,
        "win_rate": sum(d > 0 for d in diffs) / len(diffs),
        "worst5_a": sum(sorted(a)[:tail]) / tail, "worst5_b": sum(sorted(b)[:tail]) / tail,
        "n": len(diffs),
    }


DRIFT_PRESETS = ("calm", "toxic", "trending", "flash_crash")
DRIFT_SEEDS = (11, 12, 13)


def drift_summary(duration_s: float = 20.0) -> dict:
    """A small deterministic benchmark: mean solo metrics of our two GLFT agents per regime.
    Pinned in tests/data/benchmark_baseline.json so that CI catches a strategy regression."""
    sweep = run_sweep(list(DRIFT_PRESETS), list(DRIFT_SEEDS), duration_s, ["glft_tox", "glft_plain"])
    out = {}
    for key, by_preset in sweep.table.items():
        for preset, metrics in by_preset.items():
            out[f"{key}/{preset}"] = {
                "pnl_ticks": round(sum(m.pnl_ticks for m in metrics) / len(metrics), 1),
                "max_drawdown_ticks": round(max(m.max_drawdown_ticks for m in metrics), 1),
                "inv_max_abs": max(m.inv_max_abs for m in metrics),
            }
    return out
