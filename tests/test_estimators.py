import math

import numpy as np

from mm.agent.estimators import (
    EwmaVol, FillIntensity, JumpDetector, OfiBeta, OfiSignal, ToxicityPosterior, microprice,
)
from mm.core.types import BookTop, Side

S = 1_000_000_000


def test_ewma_vol_recovers_known_sigma():
    rng = np.random.default_rng(0)
    vol = EwmaVol(halflife_s=300.0)
    mid = 10_000.0
    for i in range(36_000):  # one hour at 100 ms
        mid += 2.0 * math.sqrt(0.1) * rng.standard_normal()
        vol.update(i * S // 10, mid)
    assert abs(vol.sigma - 2.0) < 0.2


def test_ewma_vol_prior_and_floor():
    vol = EwmaVol(prior_sigma=1.5)
    assert vol.sigma == 1.5
    for i in range(2000):
        vol.update(i * S, 100.0)
    assert vol.sigma >= 1e-6


def test_fill_intensity_recovers_A_kappa():
    rng = np.random.default_rng(1)
    fit = FillIntensity(window_s=1e9)
    for delta in (1, 2, 3, 4):
        exposure = 4000.0
        fit.record_exposure(0, Side.BUY, delta, int(exposure * S))
        for _ in range(rng.poisson(2.0 * math.exp(-0.8 * delta) * exposure)):
            fit.record_fill(0, Side.BUY, delta)
    A, kappa = fit.params()
    assert abs(A - 2.0) < 0.4 and abs(kappa - 0.8) < 0.16


def test_fill_intensity_uses_priors_without_data():
    assert FillIntensity(prior_A=1.0, prior_kappa=0.5).params() == (1.0, 0.5)


def test_ofi_positive_when_bids_build_up():
    ofi = OfiSignal()
    ofi.update(BookTop(0, 99, 101, 5, 5))
    ofi.update(BookTop(1, 100, 101, 8, 5))
    assert 0 < ofi.value <= 1
    ofi.update(BookTop(2, 100, 101, 8, 40))  # offers pile up
    assert ofi.value < 0


def test_ofi_beta_learns_sign_and_is_clipped():
    beta = OfiBeta(clip=2.0)
    for _ in range(200):
        beta.update(0.5, 0.5)
        beta.update(-0.5, -0.5)
    assert 0.8 < beta.beta <= 1.0
    for _ in range(200):
        beta.update(1.0, 50.0)
    assert beta.beta == 2.0


def test_microprice_leans_to_thin_side():
    assert microprice(99, 101, 10, 1) > 100
    assert microprice(99, 101, 0, 0) == 100


def _feed(tox, n, move_fn):
    t = 0
    for i in range(n):
        tox.on_fill(t, Side.BUY, 100, 100.0)
        t += S
        tox.on_mid(t, 100.0 + move_fn(i), 1.0)
    return t


def test_toxicity_rises_with_adverse_fills_and_decays():
    tox = ToxicityPosterior()
    t = _feed(tox, 60, lambda i: -5.0)
    assert tox.alpha > 0.7 and tox.informed_move > 3
    tox.on_mid(t + 300 * S, 100.0, 1.0)  # no fills for a long time: belief reverts to prior
    assert tox.alpha < 0.15


def test_toxicity_stays_low_on_noise_fills():
    rng = np.random.default_rng(2)
    tox = ToxicityPosterior()
    _feed(tox, 200, lambda i: rng.standard_normal())
    assert tox.alpha < 0.3


def test_jump_detector_flags_large_move_only():
    det = JumpDetector(j=4.0)
    assert not det.update(0, 100.0, 1.0)
    assert not det.update(S // 10, 101.0, 1.0)
    assert det.update(S // 5, 112.0, 1.0)
    assert not det.update(10 * S, 112.0, 1.0)


def test_fill_intensity_slope_not_pinned_by_barely_visited_buckets():
    """Regression: near-empty distance buckets used to sit exactly on the prior curve and,
    being far out, dictated the fitted slope."""
    fit = FillIntensity(window_s=1e9)
    for delta in (0, 1, 2, 3, 4):
        fit.record_exposure(0, Side.BUY, delta, 100 * S)
        for _ in range(round(100 * 2.0 * math.exp(-0.15 * delta))):
            fit.record_fill(0, Side.BUY, delta)
    for delta in (8, 10, 14, 20):  # a few milliseconds each
        fit.record_exposure(0, Side.BUY, delta, S // 100)
    _, kappa = fit.params()
    assert abs(kappa - 0.15) < 0.05
