"""Gueant-Lehalle-Fernandez-Tapia asymptotic quotes with an adverse-selection floor.

Fills arrive at lambda(delta) = A * exp(-kappa * delta); inventory q is in quote-size units.
    c1 = ln(1 + gamma/kappa) / gamma
    c2 = sqrt( sigma^2 gamma / (2 A kappa) * (1 + gamma/kappa)^(1 + kappa/gamma) )
    bid distance = c1 + (2q + 1)/2 * c2,  ask distance = c1 - (2q - 1)/2 * c2
i.e. half-spread c1 + c2/2 around a reservation price shifted by -q * c2.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


def glft_coefficients(sigma: float, A: float, kappa: float, gamma: float) -> tuple[float, float]:
    c1 = math.log1p(gamma / kappa) / gamma
    c2 = math.sqrt(
        sigma**2 * gamma / (2 * A * kappa) * math.exp((1 + kappa / gamma) * math.log1p(gamma / kappa))
    )
    return c1, c2


def gamma_from_budget(sigma: float, A: float, kappa: float, q_max_units: float) -> float:
    """Risk aversion implied by the inventory budget: at |q| = q_max the reservation shift
    q_max * c2 equals one full quoted spread 2 * (c1 + c2/2). Monotone in gamma: bisect."""

    def excess(gamma: float) -> float:
        c1, c2 = glft_coefficients(sigma, A, kappa, gamma)
        return q_max_units * c2 - 2 * (c1 + c2 / 2)

    lo, hi = 1e-4, 10.0
    if excess(lo) >= 0:
        return lo
    if excess(hi) <= 0:
        return hi
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if excess(mid) < 0 else (lo, mid)
    return (lo + hi) / 2


@dataclass(frozen=True)
class QuoteDecision:
    bid_px: int | None
    ask_px: int | None
    bid_qty: int
    ask_qty: int


def compute_quotes(
    fair: float, q_units: float, c1: float, c2: float, delta_gm: float, min_half: float,
    q_max_units: float, base_size: int,
) -> QuoteDecision:
    half = max(c1 + c2 / 2, delta_gm, min_half)
    reservation = fair - q_units * c2
    # The inventory skew may move a quote up to fair value, never through it: unwinding by
    # paying more than an asset is worth only locks in a loss, worst when the mid has drifted.
    bid = min(math.floor(reservation - half), math.floor(fair))
    ask = max(math.ceil(reservation + half), math.ceil(fair))
    if bid >= ask:
        ask = bid + 1

    shrunk = round(base_size * max(1.0 - abs(q_units) / q_max_units, 0.0))
    bid_qty = shrunk if q_units > 0 else base_size
    ask_qty = shrunk if q_units < 0 else base_size
    if bid < 1:
        bid_qty = 0
    if ask < 1:
        ask_qty = 0
    return QuoteDecision(
        bid if bid_qty else None, ask if ask_qty else None, bid_qty, ask_qty
    )
