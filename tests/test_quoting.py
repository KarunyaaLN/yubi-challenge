import math

from hypothesis import given
from hypothesis import strategies as st

from mm.agent.quoting import compute_quotes, gamma_from_budget, glft_coefficients


def quotes(fair=100.0, q=0.0, c1=2.0, c2=0.5, gm=0.0, min_half=1.0, q_max=10.0, size=5):
    return compute_quotes(fair, q, c1, c2, gm, min_half, q_max, size)


def test_glft_matches_hand_computed_values():
    c1, c2 = glft_coefficients(sigma=1.0, A=1.0, kappa=0.5, gamma=0.1)
    assert math.isclose(c1, 10 * math.log(1.2), rel_tol=1e-12)
    assert math.isclose(c2, math.sqrt(0.1 * 1.2 ** 6.0), rel_tol=1e-12)


def test_gamma_from_budget_satisfies_condition():
    gamma = gamma_from_budget(1.0, 1.0, 0.5, 10.0)
    c1, c2 = glft_coefficients(1.0, 1.0, 0.5, gamma)
    assert math.isclose(10.0 * c2, 2 * (c1 + c2 / 2), rel_tol=1e-6)


@given(st.floats(2, 1e5), st.floats(-10, 10), st.floats(0.01, 50), st.floats(0, 20), st.floats(0, 30))
def test_bid_below_ask(fair, q, c1, c2, gm):
    d = quotes(fair=fair, q=q, c1=c1, c2=c2, gm=gm)
    if d.bid_px is not None and d.ask_px is not None:
        assert 1 <= d.bid_px < d.ask_px


def test_long_inventory_lowers_both_quotes():
    flat, long_ = quotes(), quotes(q=6)
    assert long_.bid_px < flat.bid_px and long_.ask_px < flat.ask_px
    assert long_.bid_qty < flat.bid_qty and long_.ask_qty == flat.ask_qty


def test_short_inventory_raises_both_quotes():
    flat, short = quotes(), quotes(q=-6)
    assert short.bid_px > flat.bid_px and short.ask_px > flat.ask_px
    assert short.ask_qty < flat.ask_qty


@given(st.floats(10, 1000), st.floats(-9, 9), st.floats(0, 40), st.floats(0, 40))
def test_spread_non_decreasing_in_toxicity(fair, q, a, b):
    lo, hi = sorted((a, b))
    x, y = quotes(fair=fair + 100, q=q, gm=lo), quotes(fair=fair + 100, q=q, gm=hi)
    assert y.ask_px - y.bid_px >= x.ask_px - x.bid_px


def test_no_adding_side_at_limit():
    d = quotes(q=10)
    assert d.bid_px is None and d.bid_qty == 0 and d.ask_px is not None
    d = quotes(q=-12)
    assert d.ask_px is None and d.bid_px is not None


def test_quotes_finite_on_cold_start():
    c1, c2 = glft_coefficients(sigma=1e-6, A=0.01, kappa=5.0, gamma=0.07)
    d = quotes(c1=c1, c2=c2)
    assert 1 <= d.bid_px < d.ask_px < 200


def test_never_pays_through_fair_value_to_unwind():
    """Regression: short near the cap, the skew lifted our bid above fair value. With no
    liquidity provider the mid had drifted 150 ticks above value, and after the kill switch
    we bought back above even that mid, losing ~180 ticks a lot."""
    short = quotes(fair=100.0, q=-9.0, c1=1.0, c2=3.0)
    assert short.bid_px is not None and short.bid_px <= 100
    long = quotes(fair=100.0, q=9.0, c1=1.0, c2=3.0)
    assert long.ask_px is not None and long.ask_px >= 100


@given(st.floats(10, 1e5), st.floats(-10, 10), st.floats(0.01, 20), st.floats(0.01, 20),
       st.floats(0, 20))
def test_quotes_never_cross_fair_value(fair, q, c1, c2, gm):
    d = quotes(fair=fair, q=q, c1=c1, c2=c2, gm=gm)
    assert d.bid_px is None or d.bid_px <= fair
    assert d.ask_px is None or d.ask_px >= fair
