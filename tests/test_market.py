import numpy as np
import pytest

from mm.market.fundamental import PRESETS, FundamentalPath, RegimeParams, sample_regime

S = 1_000_000_000


@pytest.mark.parametrize("preset", sorted(PRESETS))
def test_regime_sampled_within_preset_ranges(preset):
    for seed in range(50):
        p = sample_regime(np.random.default_rng(seed), preset)
        for name, (lo, hi) in PRESETS[preset].items():
            value = abs(getattr(p, name)) if name == "drift" else getattr(p, name)
            assert lo <= value <= hi, (name, value)


def test_fundamental_floored_at_one_tick():
    params = RegimeParams(sigma=5.0, jump_rate=0.0, jump_std=0.0, drift=-5.0, crash=True)
    path = FundamentalPath.generate(np.random.default_rng(1), params, 20.0, 60 * S)
    assert path.values.min() >= 1.0
    assert path.value_at(60 * S) >= 1.0 and path.value_at(10_000 * S) >= 1.0


def test_flash_crash_has_big_jump():
    params = sample_regime(np.random.default_rng(3), "flash_crash")
    path = FundamentalPath.generate(np.random.default_rng(3), params, 10_000.0, 90 * S)
    steps = np.diff(path.values)
    i = int(steps.argmin())
    assert steps[i] < -20
    t = (i + 1) * path.dt_ns
    assert 30 * S <= t <= 60 * S and t in path.jump_times_ns
