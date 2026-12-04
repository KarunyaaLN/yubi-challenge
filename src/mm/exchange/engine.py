"""Exchange: order-entry latency, matching, fees and event fan-out around the book."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from mm.core.types import (
    Accepted, Action, BookTop, CancelAll, Cancelled, CancelOrder, Event, Fill, Filled,
    Order, PlaceOrder, Rejected, RejectReason, Side, TradePrint,
)
from mm.exchange.order_book import OrderBook
from mm.sim.clock import Clock

DEPTH_LEVELS = 5


@dataclass(frozen=True)
class FeeSchedule:
    """Fees per lot in sub-ticks. Negative maker value is a rebate.

    Default: makers free, takers pay 0.2 tick per lot.
    """

    maker_subticks: int = 0
    taker_subticks: int = 20


@dataclass(slots=True)
class _Participant:
    latency_ns: int
    on_event: Callable[[Event], None]
    subscribe: bool = True  # receives public BookTop / TradePrint events


class Exchange:
    def __init__(self, clock: Clock, fees: FeeSchedule) -> None:
        self.clock = clock
        self.fees = fees
        self.book = OrderBook()
        self._participants: dict[str, _Participant] = {}
        self._fill_listeners: list[Callable[[Fill], None]] = []
        self._top_listeners: list[Callable[[BookTop], None]] = []
        self._next_order_id = 0
        self._owner_of: dict[int, str] = {}
        self._last_top: tuple[tuple, tuple] = ((), ())

    def register(
        self, pid: str, latency_ns: int, on_event: Callable[[Event], None], subscribe: bool = True
    ) -> None:
        if pid in self._participants:
            raise ValueError(f"duplicate participant {pid}")
        self._participants[pid] = _Participant(latency_ns, on_event, subscribe)

    def add_fill_listener(self, fn: Callable[[Fill], None]) -> None:
        self._fill_listeners.append(fn)

    def add_top_listener(self, fn: Callable[[BookTop], None]) -> None:
        self._top_listeners.append(fn)

    def send(self, pid: str, action: Action) -> int:
        """Submit an action; it takes effect after the sender's latency."""
        order_id = 0
        if isinstance(action, PlaceOrder):
            self._next_order_id += 1
            order_id = self._next_order_id
            self._owner_of[order_id] = pid
        at = self.clock.now_ns + self._participants[pid].latency_ns
        self.clock.schedule(at, partial(self._apply, pid, action, order_id))
        return order_id

    # -- internals ---------------------------------------------------------
    def _apply(self, pid: str, action: Action, order_id: int) -> None:
        if isinstance(action, PlaceOrder):
            self._place(pid, action, order_id)
        elif isinstance(action, CancelOrder):
            self._cancel(pid, action.order_id)
        elif isinstance(action, CancelAll):
            for order in self.book.open_orders(pid):
                self._cancel(pid, order.order_id)
        self._publish_top()

    def _cancel(self, pid: str, order_id: int) -> None:
        now = self.clock.now_ns
        qty = self.book.cancel(order_id) if self._owner_of.get(order_id) == pid else 0
        if qty:
            self._deliver(pid, Cancelled(now, order_id, qty))
        else:
            self._deliver(pid, Rejected(now, order_id, RejectReason.UNKNOWN_ORDER))

    def _place(self, pid: str, action: PlaceOrder, order_id: int) -> None:
        now = self.clock.now_ns
        order = Order(
            order_id, pid, action.side, action.price, action.qty, now,
            post_only=action.post_only, ioc=action.ioc,
        )
        result = self.book.submit(order)
        if result.reject:
            self._deliver(pid, Rejected(now, order_id, result.reject))
            return
        self._deliver(pid, Accepted(now, order))
        for cancelled_id, qty in result.stp_cancelled:
            self._deliver(pid, Cancelled(now, cancelled_id, qty))
        taker_remaining = order.qty
        for fill in result.fills:
            taker_remaining -= fill.qty
            for listener in self._fill_listeners:
                listener(fill)
            self._deliver(
                fill.maker_id,
                Filled(now, fill, fill.taker_side.opposite, self.book.remaining(fill.maker_order_id)),
            )
            self._deliver(pid, Filled(now, fill, fill.taker_side, taker_remaining))
            self._broadcast(TradePrint(now, fill.price, fill.qty, fill.taker_side))
        if order.ioc and taker_remaining:
            self._deliver(pid, Cancelled(now, order_id, taker_remaining))

    def _publish_top(self) -> None:
        bids = tuple(self.book.depth(Side.BUY, DEPTH_LEVELS))
        asks = tuple(self.book.depth(Side.SELL, DEPTH_LEVELS))
        if (bids, asks) == self._last_top:
            return
        self._last_top = (bids, asks)
        bid, bid_size = bids[0] if bids else (None, 0)
        ask, ask_size = asks[0] if asks else (None, 0)
        event = BookTop(self.clock.now_ns, bid, ask, bid_size, ask_size, bids, asks)
        for listener in self._top_listeners:
            listener(event)
        self._broadcast(event)

    def _broadcast(self, event: Event) -> None:
        for pid, participant in self._participants.items():
            if participant.subscribe:
                self._deliver(pid, event)

    def _deliver(self, pid: str, event: Event) -> None:
        participant = self._participants[pid]
        self.clock.schedule(
            self.clock.now_ns + participant.latency_ns, partial(participant.on_event, event)
        )
