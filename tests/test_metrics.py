import math

from mm.accounting.ledger import Ledger
from mm.agent.baselines import STRATEGIES
from mm.analytics.metrics import compute_metrics, latency_percentiles, max_drawdown, mean_ci
from mm.core.types import Fill, Side
from mm.exchange.engine import FeeSchedule
from mm.market.fundamental import FundamentalPath, RegimeParams
from mm.runner.scenario import RunResult, preset_config, run_scenario

import numpy as np

S = 1_000_000_000


def synthetic():
    fees = FeeSchedule(0, 0)
    ledger = Ledger(fees)
    fill = Fill(1, 5 * S, 100, 2, "me", "them", 1, 2, Side.SELL)  # we buy 2 at 100
    ledger.on_fill(fill)
    path = FundamentalPath(np.full(10, 98.0), S, [])
    mids = [(0, 101.0), (5 * S + 1, 99.0), (5 * S + S // 2, 98.0)]
    return RunResult(
        preset_config("calm", duration_s=20), RegimeParams(1, 0, 0, 0), [fill], ledger, mids,
        path, {"me": "mm", "them": "informed"}, submitted={"me": 8},
    )


def test_markout_capture_and_informed_share():
    m = compute_metrics(synthetic(), "me")
    assert m.spread_captured_ticks == 1.0  # mid 101 before the fill, bought at 100
    assert m.markouts["1s"] == -2.0 and m.markouts["100ms"] == -1.0
    assert m.adverse_cost_ticks == (1.0 - -2.0) * 2
    assert m.pnl_ticks == -4.0 and m.informed_share_true == 1.0 and m.fill_ratio == 0.25
    assert m.inv_max_abs == 2


def test_drawdown_on_known_series():
    assert max_drawdown([0, 5, 3, 8, 1, 2]) == 7


def test_mean_ci_known_values():
    mean, lo, hi = mean_ci([1, 2, 3, 4, 5])
    half = 2.776 * math.sqrt(2.5) / math.sqrt(5)
    assert mean == 3 and math.isclose(hi - mean, half) and math.isclose(mean - lo, half)
    assert mean_ci([7]) == (7, 7, 7)


def test_latency_percentiles():
    p = latency_percentiles(list(range(1, 101)))
    assert p["p50_us"] < p["p99_us"] <= 0.1


def test_metrics_on_real_run_are_finite():
    r = run_scenario(preset_config("toxic", seed=1, duration_s=30), {"a": STRATEGIES["glft_tox"]})
    m = compute_metrics(r, "a")
    for value in (m.pnl_ticks, m.sharpe, m.max_drawdown_ticks, m.fill_ratio, *m.markouts.values()):
        assert math.isfinite(value)
    assert 0 < m.fill_ratio <= 1 and 0 < m.alpha_pred_mean < 1
