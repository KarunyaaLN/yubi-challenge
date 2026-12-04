"""Background population: the flow a market maker earns from, and the flow that hurts it.

These read the book directly (they are the environment, not the agent under test);
their orders still pay entry latency.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from functools import partial

import numpy as np

from mm.core.types import CancelOrder, Event, PlaceOrder, Side
from mm.exchange.engine import Exchange
from mm.market.fundamental import FundamentalPath
from mm.sim.clock import Clock

SWEEP_TICKS = 10  # how far through the touch a "market" IOC is allowed to walk


@dataclass
class SimContext:
    clock: Clock
    exchange: Exchange
    fundamental: FundamentalPath
    duration_ns: int


class Participant:
    kind = "base"

    def __init__(self, pid: str, latency_ns: int, rng: np.random.Generator) -> None:
        self.pid = pid
        self.latency_ns = latency_ns
        self.rng = rng

    def start(self, ctx: SimContext) -> None:
        self.ctx = ctx
        ctx.exchange.register(self.pid, self.latency_ns, self.on_event, subscribe=False)

    def on_event(self, event: Event) -> None:
        pass

    def send(self, action) -> int:
        return self.ctx.exchange.send(self.pid, action)

    def after(self, delay_ns: int, fn) -> None:
        t = self.ctx.clock.now_ns + delay_ns
        if t <= self.ctx.duration_ns:
            self.ctx.clock.schedule(t, fn)

    def ioc(self, side: Side, price: int, qty: int) -> None:
        if price > 0:
            self.send(PlaceOrder(side, price, qty, post_only=False, ioc=True))

    def mid(self) -> float | None:
        bid, ask = self.ctx.exchange.book.best_bid(), self.ctx.exchange.book.best_ask()
        return None if bid is None or ask is None else (bid + ask) / 2


class PoissonTrader(Participant):
    def __init__(self, pid, latency_ns, rng, rate_per_s: float) -> None:
        super().__init__(pid, latency_ns, rng)
        self.rate_per_s = rate_per_s

    def start(self, ctx: SimContext) -> None:
        super().start(ctx)
        self._arm()

    def _arm(self) -> None:
        self.after(int(self.rng.exponential(1e9 / self.rate_per_s)) + 1, self._wake)

    def _wake(self) -> None:
        self.act()
        self._arm()

    def act(self) -> None:
        raise NotImplementedError


class NoiseTrader(PoissonTrader):
    """Uninformed: random side, mostly marketable, some short-lived limit orders."""

    kind = "noise"

    def __init__(self, pid, latency_ns, rng, rate_per_s=1.5, limit_prob=0.3) -> None:
        super().__init__(pid, latency_ns, rng, rate_per_s)
        self.limit_prob = limit_prob

    def act(self) -> None:
        side = Side.BUY if self.rng.random() < 0.5 else Side.SELL
        qty = int(self.rng.integers(1, 6))
        book = self.ctx.exchange.book
        if self.rng.random() < self.limit_prob:
            mid = self.mid() or self.ctx.fundamental.value_at(self.ctx.clock.now_ns)
            price = round(mid - int(side) * int(self.rng.integers(1, 6)))
            if price > 0:
                oid = self.send(PlaceOrder(side, price, qty, post_only=False))
                self.after(int(self.rng.exponential(3e9)) + 1, partial(self.send, CancelOrder(oid)))
            return
        touch = book.best_ask() if side is Side.BUY else book.best_bid()
        if touch is not None:
            self.ioc(side, touch + int(side) * SWEEP_TICKS, qty)


class InformedTrader(PoissonTrader):
    """Sees a noisy version of the value `horizon_ns` ahead and trades the edge."""

    kind = "informed"

    def __init__(self, pid, latency_ns, rng, rate_per_s=0.7, horizon_ns=1_000_000_000,
                 noise_std=0.5, edge_ticks=1.0) -> None:
        super().__init__(pid, latency_ns, rng, rate_per_s)
        self.horizon_ns = horizon_ns
        self.noise_std = noise_std
        self.edge_ticks = edge_ticks

    def act(self) -> None:
        est = self.ctx.fundamental.value_at(self.ctx.clock.now_ns + self.horizon_ns)
        est += self.noise_std * float(self.rng.standard_normal())
        book = self.ctx.exchange.book
        bid, ask = book.best_bid(), book.best_ask()
        qty = int(self.rng.integers(2, 9))
        if ask is not None and est - ask > self.edge_ticks:
            self.ioc(Side.BUY, math.floor(est - self.edge_ticks), qty)
        elif bid is not None and bid - est > self.edge_ticks:
            self.ioc(Side.SELL, math.ceil(est + self.edge_ticks), qty)


class MomentumTrader(PoissonTrader):
    """Chases the recent mid return; creates one-sided flow."""

    kind = "momentum"

    def __init__(self, pid, latency_ns, rng, rate_per_s=1.0, lookback_ns=5_000_000_000,
                 threshold_ticks=3.0) -> None:
        super().__init__(pid, latency_ns, rng, rate_per_s)
        self.lookback_ns = lookback_ns
        self.threshold_ticks = threshold_ticks
        self._history: deque[tuple[int, float]] = deque()

    def act(self) -> None:
        mid = self.mid()
        if mid is None:
            return
        now = self.ctx.clock.now_ns
        history = self._history
        history.append((now, mid))
        while history[0][0] < now - self.lookback_ns:
            history.popleft()
        move = mid - history[0][1]
        if abs(move) < self.threshold_ticks:
            return
        side = Side.BUY if move > 0 else Side.SELL
        book = self.ctx.exchange.book
        touch = book.best_ask() if side is Side.BUY else book.best_bid()
        if touch is not None:
            self.ioc(side, touch + int(side) * 2, int(self.rng.integers(1, 6)))


class LatencySniper(Participant):
    """Reacts to value jumps faster than anyone else and hits stale quotes."""

    kind = "sniper"

    def start(self, ctx: SimContext) -> None:
        super().start(ctx)
        for t in ctx.fundamental.jump_times_ns:
            if t <= ctx.duration_ns:
                ctx.clock.schedule(t, self._snipe)

    def _snipe(self) -> None:
        value = self.ctx.fundamental.value_at(self.ctx.clock.now_ns)
        book = self.ctx.exchange.book
        bid, ask = book.best_bid(), book.best_ask()
        if ask is not None and ask < value - 1:
            self.ioc(Side.BUY, math.floor(value - 1), 20)
        if bid is not None and bid > value + 1:
            self.ioc(Side.SELL, math.ceil(value + 1), 20)


class BackgroundLP(Participant):
    """Thin passive depth away from the touch, refreshed every second."""

    kind = "lp"

    def __init__(self, pid, latency_ns, rng, levels=5, offset_ticks=4, size=5,
                 refresh_ns=1_000_000_000) -> None:
        super().__init__(pid, latency_ns, rng)
        self.levels = levels
        self.offset_ticks = offset_ticks
        self.size = size
        self.refresh_ns = refresh_ns
        self._live: list[int] = []

    def start(self, ctx: SimContext) -> None:
        super().start(ctx)
        self._refresh()

    def _refresh(self) -> None:
        centre = self.ctx.fundamental.value_at(self.ctx.clock.now_ns)
        centre += float(self.rng.standard_normal())
        stale, self._live = self._live, []
        for i in range(self.levels):
            offset = self.offset_ticks + 2 * i
            for side, price in ((Side.BUY, math.floor(centre - offset)),
                                (Side.SELL, math.ceil(centre + offset))):
                if price > 0:
                    self._live.append(self.send(PlaceOrder(side, price, self.size)))
        for order_id in stale:  # cancel after placing, so the book never blinks empty
            self.send(CancelOrder(order_id))
        self.after(self.refresh_ns, self._refresh)
