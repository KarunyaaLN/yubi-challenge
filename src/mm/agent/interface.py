"""Strategy and exchange-adapter seam. A real tournament needs only a new adapter."""
from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter_ns
from typing import Protocol

from mm.accounting.ledger import Ledger
from mm.core.types import (
    SUBTICKS_PER_TICK, Accepted, Action, BookTop, CancelAll, CancelOrder, Event, Filled, PlaceOrder,
    Side, Timer, TradePrint,
)
from mm.exchange.engine import Exchange
from mm.risk.gate import RiskGate
from mm.risk.tracker import LiveOrder, OrderTracker
from mm.sim.clock import Clock

# A reference price older than this (no external two-sided book, no external trade) is dropped.
REFERENCE_TTL_NS = 5_000_000_000


@dataclass(frozen=True)
class MarketState:
    """What a strategy sees. Best prices and sizes EXCLUDE the agent's own orders, so its
    reference price can never chase its own quotes."""

    now_ns: int
    best_bid: int | None
    best_ask: int | None
    bid_size: int
    ask_size: int
    ref_mid: float | None
    last_trade: int | None
    position: int
    pnl_subticks: int
    live_orders: tuple[LiveOrder, ...]


class Strategy(Protocol):
    timer_ns: int

    def on_event(self, event: Event, state: MarketState) -> list[Action]: ...
    def on_timer(self, state: MarketState) -> list[Action]: ...


class ExchangeAdapter(Protocol):
    """Implement these two for a live venue; strategy and risk gate stay unchanged."""

    def state(self) -> MarketState: ...
    def submit(self, actions: list[Action]) -> None: ...


class SimAdapter:
    """Connects one strategy to the simulated exchange. Every action passes the risk gate."""

    def __init__(
        self, pid: str, exchange: Exchange, ledger: Ledger, strategy: Strategy, gate: RiskGate,
        clock: Clock, latency_ns: int, end_ns: int,
    ) -> None:
        self.pid = pid
        self.exchange = exchange
        self.ledger = ledger
        self.strategy = strategy
        self.gate = gate
        self.clock = clock
        self.end_ns = end_ns
        self.tracker = OrderTracker()
        self.quotes: list[tuple[int, int | None, int | None]] = []
        self.decision_ns: list[int] = []
        self.submitted_qty = 0
        self.alpha_samples: list[float] = []  # for calibration reports only
        self._accepted: set[int] = set()
        self._top: BookTop | None = None
        self._market: tuple[int | None, int | None, int, int] = (None, None, 0, 0)
        self._ref_mid: float | None = None
        self._ref_ns = 0
        self._mark: float | None = None  # last valid reference, for PnL only (never expires)
        self._last_trade: int | None = None
        self._last_trade_ns = 0
        self._own_prints: list[tuple[int, int, int]] = []
        # Position and cash as reported to us (not the exchange's ledger, which is ahead by
        # one latency): the strategy and the gate must never act on fills not yet received.
        self.position = 0
        self.cash_subticks = 0
        exchange.register(pid, latency_ns, self._on_event)
        clock.schedule(clock.now_ns + strategy.timer_ns, self._on_timer)

    # -- market view ---------------------------------------------------------
    def _external_best(self, levels, side: Side) -> tuple[int | None, int]:
        own: dict[int, int] = {}
        for order in self.tracker.orders.values():
            if order.side is side and order.order_id in self._accepted:
                own[order.price] = own.get(order.price, 0) + order.remaining
        for price, size in levels:
            external = size - own.get(price, 0)
            if external > 0:
                return price, external
        return None, 0

    def _refresh_market(self) -> None:
        if self._top is None:
            return
        bid, bid_size = self._external_best(self._top.bids, Side.BUY)
        ask, ask_size = self._external_best(self._top.asks, Side.SELL)
        self._market = (bid, ask, bid_size, ask_size)
        now = self.clock.now_ns
        if bid is not None and ask is not None:
            self._ref_mid, self._ref_ns = (bid + ask) / 2, now
        elif self._last_trade is not None and self._last_trade_ns > self._ref_ns:
            self._ref_mid, self._ref_ns = float(self._last_trade), self._last_trade_ns
        if self._ref_mid is not None and now - self._ref_ns > REFERENCE_TTL_NS:
            self._ref_mid = None
        if self._ref_mid is not None:
            self._mark = self._ref_mid

    def state(self) -> MarketState:
        bid, ask, bid_size, ask_size = self._market
        # Mark to the last known price; with no price at all we cannot hold a position.
        pnl = self.cash_subticks
        if self._mark is not None:
            pnl += round(self.position * self._mark * SUBTICKS_PER_TICK)
        return MarketState(
            self.clock.now_ns, bid, ask, bid_size, ask_size, self._ref_mid, self._last_trade,
            self.position, pnl,
            self.tracker.views(),  # frozen copies: strategies cannot touch the tracker
        )

    def _on_own_fill(self, event: Filled) -> None:
        fill = event.fill
        fees = self.exchange.fees
        fee = fees.taker_subticks if fill.taker_id == self.pid else fees.maker_subticks
        self.position += int(event.side) * fill.qty
        self.cash_subticks -= int(event.side) * fill.price * fill.qty * SUBTICKS_PER_TICK
        self.cash_subticks -= fee * fill.qty
        self._own_prints.append((event.ts_ns, fill.price, fill.qty))

    # -- order flow ------------------------------------------------------------
    def submit(self, actions: list[Action], state: MarketState | None = None) -> None:
        # The gate runs even with no actions: it tracks peak PnL and the kill switch.
        if state is None:
            state = self.state()
        approved = self.gate.filter(
            actions, state.position, state.pnl_subticks, state.ref_mid, self.tracker,
            self.clock.now_ns,
        )
        for action in approved:
            order_id = self.exchange.send(self.pid, action)
            if isinstance(action, PlaceOrder):
                self.tracker.on_sent(order_id, action, self.clock.now_ns)
                self.submitted_qty += action.qty
            elif isinstance(action, CancelOrder):
                self.tracker.on_cancel_sent(action.order_id)
            elif isinstance(action, CancelAll):
                for live_id in self.tracker.live_ids():
                    self.tracker.on_cancel_sent(live_id)

    # -- callbacks ---------------------------------------------------------------
    def _on_event(self, event: Event) -> None:
        if isinstance(event, Accepted):
            self._accepted.add(event.order.order_id)
        elif isinstance(event, Filled):
            self._on_own_fill(event)
        elif isinstance(event, TradePrint):
            own = (event.ts_ns, event.price, event.qty)
            if own in self._own_prints:  # our own trade is not evidence of the market price
                self._own_prints.remove(own)
            else:
                self._last_trade, self._last_trade_ns = event.price, event.ts_ns
            self._refresh_market()
        self.tracker.on_event(event)
        if isinstance(event, BookTop):
            self._top = event
            self._refresh_market()
        state = self.state()
        started = perf_counter_ns()
        actions = self.strategy.on_event(event, state)
        self.decision_ns.append(perf_counter_ns() - started)
        self.submit(actions, state)  # strategies cannot change adapter state, so it is reused

    def _on_timer(self) -> None:
        self._refresh_market()
        state = self.state()
        started = perf_counter_ns()
        actions = self.strategy.on_event(Timer(state.now_ns), state) + self.strategy.on_timer(state)
        self.decision_ns.append(perf_counter_ns() - started)
        self.submit(actions, state)
        self.quotes.append((state.now_ns, self.tracker.own_best_bid, self.tracker.own_best_ask))
        toxicity = getattr(self.strategy, "toxicity", None)
        if toxicity is not None and getattr(self.strategy, "cfg").use_toxicity:
            self.alpha_samples.append(toxicity.alpha)
        next_ns = self.clock.now_ns + self.strategy.timer_ns
        if next_ns <= self.end_ns:
            self.clock.schedule(next_ns, self._on_timer)
