from dataclasses import replace

import pytest

from mm.agent.baselines import STRATEGIES
from mm.risk.limits import RiskLimits
from mm.runner.scenario import preset_config, run_scenario

from test_market_maker import positions_over_time

LIMITS = RiskLimits()


def run(preset, seed, strategies=("glft_tox",), duration_s=30, **overrides):
    cfg = replace(preset_config(preset, seed=seed, duration_s=duration_s), **overrides)
    return run_scenario(cfg, {k: STRATEGIES[k] for k in strategies})


def final_pnl(r, pid):
    return r.ledger.pnl(pid, r.fundamental.value_at(int(r.cfg.duration_s * 1e9)))


@pytest.mark.parametrize("preset", ["toxic", "flash_crash", "thin", "trending", "volatile"])
def test_risk_invariants_hold_in_scenario(preset):
    for seed in range(5):
        r = run(preset, seed)
        assert all(abs(p) <= LIMITS.q_max for _, p in positions_over_time(r, "glft_tox"))
        assert all(b is None or a is None or b < a for _, b, a in r.quotes["glft_tox"])


def test_loss_bounded_under_90pct_informed():
    counts = {"noise": 1, "informed": 9, "momentum": 0, "sniper": 1, "lp": 1}
    for seed in range(5):
        r = run("toxic", seed, counts=counts, duration_s=60)
        slack = LIMITS.q_max * 20 * 100  # one 20-tick gap on a full position
        assert final_pnl(r, "glft_tox") >= -(LIMITS.max_drawdown_subticks + slack)


def test_beats_baselines_head_to_head_across_hostile_regimes():
    """Same book, same flow. Claim is about the average over hostile regimes, which is what
    held up on held-out seeds; it is NOT claimed that every regime or solo run wins."""
    total = {"glft_tox": 0, "fixed": 0, "penny": 0}
    for preset in ["toxic", "volatile", "trending", "flash_crash"]:
        for seed in range(300, 306):
            r = run(preset, seed, strategies=tuple(total), duration_s=60)
            for key in total:
                total[key] += final_pnl(r, key)
    assert total["glft_tox"] > total["fixed"]
    assert total["glft_tox"] > total["penny"]


def test_carries_far_less_inventory_than_fixed_spread():
    ours, fixed = [], []
    for seed in range(5):
        for key, out in (("glft_tox", ours), ("fixed", fixed)):
            r = run("trending", seed, strategies=(key,), duration_s=60)
            out += [abs(p) for _, p in positions_over_time(r, key)]
    assert sum(ours) / len(ours) < 0.5 * sum(fixed) / len(fixed)


def test_rival_undercut_does_not_break_invariants():
    r = run("calm", 1, strategies=("glft_tox", "penny"), duration_s=60)
    for pid in ("glft_tox", "penny"):
        assert all(abs(p) <= LIMITS.q_max for _, p in positions_over_time(r, pid))
    L = r.ledger
    assert sum(L.position(p) for p in L.pids()) == 0
