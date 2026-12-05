"""Hard risk limits enforced by the gate, independent of any strategy."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RiskLimits:
    """
    q_max: absolute inventory cap (lots), counted as if every open order filled.
    max_order_qty: fat-finger cap; a fifth of q_max.
    max_open_orders: the strategy needs two; leaves room for in-flight replaces.
    orders_per_s / burst: token bucket; 10 Hz requoting of two sides needs 20/s.
    price_band_ticks: orders further than this from the reference mid are refused.
    max_drawdown_subticks: last-resort kill switch; 5,000 ticks = every lot of q_max losing
        100 ticks. Deliberately loose: on 480 development runs, 2,000- and 1,000-tick limits
        fired in 8 and 21 runs and LOWERED both mean and worst-5% PnL, because a fired switch
        forces selling into the move. The position cap is the primary risk control.
    """

    q_max: int = 50
    max_order_qty: int = 10
    max_open_orders: int = 10
    orders_per_s: float = 50.0
    burst: int = 20
    price_band_ticks: int = 50
    max_drawdown_subticks: int = 500_000
