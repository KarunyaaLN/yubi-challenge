"""Stress map: how PnL changes as informed traders increase and our latency grows.

Every cell runs the same seeds, so cells differ only in the two stressed inputs. `edge` is
the paired difference (first strategy minus second) per cell, with a 95% interval.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from mm.agent.baselines import STRATEGIES
from mm.analytics.metrics import mean_ci
from mm.runner.scenario import preset_config, run_scenario

INFORMED = (0, 1, 2, 4, 8)
LATENCY_MS = (0.1, 0.5, 1.0, 2.0, 5.0, 10.0)
TEMPLATE = Path(__file__).resolve().parent.parent / "analytics" / "stress_template.html"


def _cell(values: list[float]) -> dict:
    mean, lo, hi = mean_ci(values)
    return {"mean": round(mean, 1), "lo": round(lo, 1), "hi": round(hi, 1), "n": len(values)}


def run_stress(preset: str, seeds: list[int], duration_s: float, strategies: list[str],
               informed=INFORMED, latency_ms=LATENCY_MS) -> dict:
    """Each strategy trades alone in every (informed count, latency) cell, on identical seeds."""
    final_ns = int(duration_s * 1e9)
    raw = {k: [[[] for _ in latency_ms] for _ in informed] for k in strategies}
    for i, n_informed in enumerate(informed):
        for j, lat in enumerate(latency_ms):
            for seed in seeds:
                base = preset_config(preset, seed=seed, duration_s=duration_s)
                cfg = replace(base, counts={**base.counts, "informed": n_informed},
                              mm_latency_ns=int(lat * 1e6))
                for key in strategies:
                    result = run_scenario(cfg, {key: STRATEGIES[key]})
                    pnl = result.ledger.pnl(key, result.fundamental.value_at(final_ns)) / 100
                    raw[key][i][j].append(pnl)
    out = {
        "preset": preset, "seeds": list(seeds), "duration_s": duration_s,
        "informed": list(informed), "latency_ms": list(latency_ms), "strategies": list(strategies),
        "cells": {k: [[_cell(c) for c in row] for row in grid] for k, grid in raw.items()},
    }
    if len(strategies) >= 2:
        a, b = strategies[0], strategies[1]
        out["edge"] = [[_cell([x - y for x, y in zip(raw[a][i][j], raw[b][i][j])])
                        for j in range(len(latency_ms))] for i in range(len(informed))]
    return out


def write_stress(stress: dict, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stress.json").write_text(json.dumps(stress, indent=2), encoding="utf-8")
    data = json.dumps(stress, separators=(",", ":")).replace("</", r"<\/")
    path = out_dir / "stress.html"
    path.write_text(TEMPLATE.read_text(encoding="utf-8").replace("__STRESS_DATA__", data), encoding="utf-8")
    return path
