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


def test_kill_switch_fires_end_to_end_and_only_flattens():
    """With a tight limit the switch must fire in a real run; after it fires, every fill
    reduces |position| (never adds or reverses)."""
    tight = RiskLimits(max_drawdown_subticks=10_000)  # 100 ticks
    fired = 0
    for seed in range(4):
        r = run("volatile", seed, duration_s=60, risk=tight)
        if not r.killed["glft_tox"]:
            continue
        fired += 1
        kill_ns = r.killed_ns["glft_tox"]
        path = positions_over_time(r, "glft_tox")
        before = [p for t, p in path if t < kill_ns]
        prev = before[-1] if before else 0
        for t, p in path:
            if t >= kill_ns + 2 * r.cfg.mm_latency_ns:  # orders already in flight may land
                assert abs(p) <= abs(prev) and p * prev >= 0
                prev = p
    assert fired >= 1


def test_survives_zero_background_liquidity():
    """No passive liquidity provider at all: the book is mostly empty."""
    counts = {"noise": 4, "informed": 1, "momentum": 1, "sniper": 1, "lp": 0}
    for seed in range(4):
        r = run("volatile", seed, counts=counts, duration_s=60)
        assert all(abs(p) <= LIMITS.q_max for _, p in positions_over_time(r, "glft_tox"))
        assert all(b is None or a is None or b < a for _, b, a in r.quotes["glft_tox"])
        assert final_pnl(r, "glft_tox") >= -LIMITS.max_drawdown_subticks


def test_own_orders_never_cross_inside_the_exchange_book(monkeypatch):
    """Checked on the exchange's real book after every action it applies, not on the log."""
    from mm.exchange.engine import Exchange
    original = Exchange._publish_top
    violations = []

    def checked(self):
        mine = self.book.open_orders("glft_tox")
        bids = [o.price for o in mine if int(o.side) == 1]
        asks = [o.price for o in mine if int(o.side) == -1]
        if bids and asks and max(bids) >= min(asks):
            violations.append(self.clock.now_ns)
        original(self)

    monkeypatch.setattr(Exchange, "_publish_top", checked)
    for preset in ("trending", "volatile", "flash_crash"):
        run(preset, 7, duration_s=60)
    assert violations == []
