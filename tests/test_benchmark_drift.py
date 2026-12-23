"""Benchmark drift guard: a small fixed benchmark must not get worse than the committed baseline.

The run is deterministic, so any change in these numbers comes from a code change. Improvements
pass; to accept a deliberate change, refresh the baseline:
    MM_UPDATE_BASELINE=1 pytest -q tests/test_benchmark_drift.py
"""
import json
import os
from pathlib import Path

from mm.runner.benchmark import drift_summary

BASELINE = Path(__file__).parent / "data" / "benchmark_baseline.json"


def test_benchmark_does_not_drift_worse():
    current = drift_summary()
    if os.environ.get("MM_UPDATE_BASELINE") == "1":
        BASELINE.parent.mkdir(exist_ok=True)
        BASELINE.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", newline="\n")
    baseline = json.loads(BASELINE.read_text())
    assert current.keys() == baseline.keys()
    for key, base in baseline.items():
        now = current[key]
        # PnL may fall by at most 10% of its size (plus 20 ticks of float slack across platforms)
        assert now["pnl_ticks"] >= base["pnl_ticks"] - 0.1 * abs(base["pnl_ticks"]) - 20, key
        assert now["max_drawdown_ticks"] <= base["max_drawdown_ticks"] * 1.2 + 20, key
        assert now["inv_max_abs"] <= base["inv_max_abs"] + 5, key
