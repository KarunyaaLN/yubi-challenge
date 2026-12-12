"""GLFT market maker with a Bayesian toxicity estimate. See the design spec, section 5.4."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from mm.agent.estimators import (
    EwmaVol, FillIntensity, JumpDetector, OfiBeta, OfiSignal, ToxicityPosterior, microprice,
)
from mm.agent.interface import MarketState
from mm.agent.quoting import compute_quotes, gamma_from_budget, glft_coefficients
from mm.core.types import (
    Action, BookTop, CancelAll, CancelOrder, Event, Filled, PlaceOrder, Side,
)
from mm.risk.limits import RiskLimits


@dataclass(frozen=True)
class MMConfig:
    """
    base_size: lots per quote (a tenth of q_max, so inventory skew has ten steps).
    min_half: never quote tighter than one tick either side.
    withdraw_alpha: above this posterior most fills are informed, so only reduce inventory.
    cooldown_ns: time out of the market after a detected jump.
    timer_ns: requote period.
    """

    base_size: int = 5
    min_half: float = 1.0
    withdraw_alpha: float = 0.6
    cooldown_ns: int = 500_000_000
    timer_ns: int = 100_000_000
    use_toxicity: bool = True
    use_ofi: bool = True


def requote(state: MarketState, side: Side, price: int | None, qty: int) -> list[Action]:
    """Move one side to (price, qty). An unchanged order is kept to keep queue priority."""
    live = [o for o in state.live_orders if o.side is side and not o.cancel_pending]
    if price is not None and len(live) == 1 and live[0].price == price and live[0].remaining <= qty:
        return []
    actions: list[Action] = [CancelOrder(o.order_id) for o in live]
    if price is not None and qty > 0:
        actions.append(PlaceOrder(side, price, qty))
    return actions


def cancels_first(actions: list[Action]) -> list[Action]:
    """Cancels go out before new orders, so a repriced quote never meets our own stale one."""
    return [a for a in actions if not isinstance(a, PlaceOrder)] + [
        a for a in actions if isinstance(a, PlaceOrder)
    ]


def passive(state: MarketState, bid: int | None, ask: int | None) -> tuple[int | None, int | None]:
    """Clamp prices so post-only quotes never cross the visible market."""
    if bid is not None and state.best_ask is not None:
        bid = min(bid, state.best_ask - 1)
    if ask is not None and state.best_bid is not None:
        ask = max(ask, state.best_bid + 1)
    return bid, ask


class MarketMaker:
    def __init__(self, cfg: MMConfig, limits: RiskLimits) -> None:
        self.cfg = cfg
        self.limits = limits
        self.timer_ns = cfg.timer_ns
        self.q_max_units = limits.q_max / cfg.base_size
        self.vol = EwmaVol()
        self.intensity = FillIntensity()
        self.ofi = OfiSignal()
        self.ofi_beta = OfiBeta()
        self.toxicity = ToxicityPosterior()
        self.jumps = JumpDetector()
        # Risk aversion comes from the inventory budget under reference market parameters.
        self.gamma = gamma_from_budget(1.0, 1.0, 0.5, self.q_max_units)
        self._cooldown_until = 0
        self.journal: list[tuple[int, str]] = []  # notable decisions, for the replay page only
        self._quoted_mid: float | None = None
        self._ofi_samples: deque[tuple[int, float, float]] = deque()

    # -- events -------------------------------------------------------------------
    def on_event(self, event: Event, state: MarketState) -> list[Action]:
        if isinstance(event, BookTop):
            self.ofi.update(BookTop(
                event.ts_ns, state.best_bid, state.best_ask, state.bid_size, state.ask_size
            ))
            if state.ref_mid is not None and self.jumps.update(
                state.now_ns, state.ref_mid, self.vol.sigma
            ):
                self._cooldown_until = state.now_ns + self.cfg.cooldown_ns
                self.journal.append((state.now_ns, "Jump detected: all quotes pulled for 0.5 s"))
                return [CancelAll()] if state.live_orders else []
            # the market moved a tick or more since we last quoted: do not wait for the timer
            if (state.ref_mid is not None and state.now_ns >= self._cooldown_until
                    and self._quoted_mid is not None
                    and abs(state.ref_mid - self._quoted_mid) >= 1.0):
                return self._quote(state, state.ref_mid)
        elif isinstance(event, Filled) and state.ref_mid is not None:
            self.toxicity.on_fill(state.now_ns, event.side, event.fill.price, state.ref_mid,
                                  event.fill.qty)
            self.intensity.record_fill(
                state.now_ns, event.side, abs(event.fill.price - state.ref_mid)
            )
        return []

    def on_timer(self, state: MarketState) -> list[Action]:
        mid = state.ref_mid
        if mid is None:
            return [CancelAll()] if state.live_orders else []
        self._learn(state, mid)
        if state.now_ns < self._cooldown_until:
            return []
        return self._quote(state, mid)

    # -- internals ------------------------------------------------------------------
    def _learn(self, state: MarketState, mid: float) -> None:
        now = state.now_ns
        self.vol.update(now, mid)
        self.toxicity.on_mid(now, mid, self.vol.sigma)
        for order in state.live_orders:
            self.intensity.record_exposure(now, order.side, abs(order.price - mid), self.timer_ns)
        samples = self._ofi_samples
        if not samples or now - samples[-1][0] >= 1_000_000_000:
            if samples:
                _, ofi_then, mid_then = samples.popleft()
                self.ofi_beta.update(ofi_then, mid - mid_then)
            samples.append((now, self.ofi.value, mid))

    def fair_value(self, state: MarketState, mid: float) -> float:
        if not self.cfg.use_ofi or state.best_bid is None or state.best_ask is None:
            return mid
        micro = microprice(state.best_bid, state.best_ask, state.bid_size, state.ask_size)
        return micro + self.ofi_beta.beta * self.ofi.value

    def _quote(self, state: MarketState, mid: float) -> list[Action]:
        cfg = self.cfg
        self._quoted_mid = mid
        A, kappa = self.intensity.params()
        c1, c2 = glft_coefficients(self.vol.sigma, A, kappa, self.gamma)
        alpha = self.toxicity.alpha if cfg.use_toxicity else 0.0
        decision = compute_quotes(
            self.fair_value(state, mid), state.position / cfg.base_size, c1, c2,
            delta_gm=alpha * self.toxicity.informed_move, min_half=cfg.min_half,
            q_max_units=self.q_max_units, base_size=cfg.base_size,
        )
        bid, ask = passive(state, decision.bid_px, decision.ask_px)
        if alpha > cfg.withdraw_alpha:  # too toxic: only quote the side that reduces
            if state.position >= 0:
                bid = None
            if state.position <= 0:
                ask = None
        return cancels_first(requote(state, Side.BUY, bid, decision.bid_qty)
                             + requote(state, Side.SELL, ask, decision.ask_qty))
