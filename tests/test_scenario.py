from dataclasses import replace
from pathlib import Path

import pytest

from mm.market.fundamental import PRESETS
from mm.runner.scenario import ScenarioConfig, load_scenario, preset_config, run_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


@pytest.mark.parametrize("preset", sorted(PRESETS))
def test_every_preset_has_a_config_file(preset):
    cfg = load_scenario(CONFIGS / f"{preset}.toml")
    assert cfg.preset == preset
    assert cfg.counts == preset_config(preset).counts


def test_same_seed_same_hash_and_different_seed_differs():
    cfg = preset_config("volatile", seed=5, duration_s=20)
    a, b = run_scenario(cfg, {}), run_scenario(cfg, {})
    assert a.fills and a.fill_log_hash == b.fill_log_hash
    assert run_scenario(replace(cfg, seed=6), {}).fill_log_hash != a.fill_log_hash


def test_book_two_sided_most_of_run():
    r = run_scenario(preset_config("calm", seed=1, duration_s=60), {})
    assert r.tops_two_sided >= 0.95 * r.tops_total > 0


def test_ledger_zero_sum_after_run():
    r = run_scenario(preset_config("volatile", seed=2, duration_s=30), {})
    L = r.ledger
    assert sum(L.position(p) for p in L.pids()) == 0
    assert sum(L.cash(p) for p in L.pids()) + L.exchange_fees() == 0


def test_informed_traders_have_positive_markout():
    """Informed flow is informed: on average the value moves their way over their horizon."""
    marks = []
    for seed in range(6):
        cfg = replace(
            preset_config("toxic", seed=seed, duration_s=120),
            counts={"noise": 0, "informed": 3, "momentum": 0, "sniper": 0, "lp": 1},
        )
        r = run_scenario(cfg, {})
        for f in r.fills:
            if r.kinds[f.taker_id] == "informed":
                move = r.fundamental.value_at(f.ts_ns + 1_000_000_000) - f.price
                marks += [int(f.taker_side) * move] * f.qty
    assert marks and sum(marks) / len(marks) > 0.5
