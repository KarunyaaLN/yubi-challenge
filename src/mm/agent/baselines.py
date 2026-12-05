"""Comparison strategies and the registry used by benchmarks and the tournament."""
from __future__ import annotations

import math
from collections.abc import Callable

from mm.agent.interface import MarketState, Strategy
from mm.agent.market_maker import MarketMaker, MMConfig, cancels_first, passive, requote
from mm.core.types import Action, Event, Side
from mm.risk.limits import RiskLimits


class _Simple:
    timer_ns = 100_000_000

    def __init__(self, size: int = 5) -> None:
        self.size = size

    def on_event(self, event: Event, state: MarketState) -> list[Action]:
        return []

    def prices(self, state: MarketState) -> tuple[int | None, int | None]:
        raise NotImplementedError

    def on_timer(self, state: MarketState) -> list[Action]:
        bid, ask = (None, None) if state.ref_mid is None else self.prices(state)
        return cancels_first(
            requote(state, Side.BUY, bid, self.size) + requote(state, Side.SELL, ask, self.size)
        )


class FixedSpreadMM(_Simple):
    """Naive baseline: constant spread around the mid, no inventory or toxicity control."""

    def __init__(self, half_ticks: int = 2, size: int = 5) -> None:
        super().__init__(size)
        self.half_ticks = half_ticks

    def prices(self, state):
        return passive(
            state,
            math.floor(state.ref_mid - self.half_ticks),
            math.ceil(state.ref_mid + self.half_ticks),
        )


class PennyJumper(_Simple):
    """Aggressive rival: always one tick better than the best external quote."""

    def prices(self, state):
        if state.best_bid is None or state.best_ask is None:
            return None, None
        bid, ask = state.best_bid + 1, state.best_ask - 1
        if bid >= ask:
            return state.best_bid, state.best_ask
        return bid, ask


def ablation_no_toxicity(limits: RiskLimits) -> MarketMaker:
    return MarketMaker(MMConfig(use_toxicity=False, use_ofi=False), limits)


STRATEGIES: dict[str, Callable[[RiskLimits], Strategy]] = {
    "glft_tox": lambda limits: MarketMaker(MMConfig(), limits),
    "glft_plain": ablation_no_toxicity,
    "fixed": lambda limits: FixedSpreadMM(),
    "penny": lambda limits: PennyJumper(),
}
