"""Own-order bookkeeping. In-flight orders and unconfirmed cancels count as live."""
from __future__ import annotations

from dataclasses import dataclass

from mm.core.types import (
    Cancelled, CancelOrder, Event, Filled, PlaceOrder, Rejected, RejectReason, Side,
)


@dataclass(slots=True)
class LiveOrder:
    order_id: int
    side: Side
    price: int
    remaining: int
    sent_ns: int
    cancel_pending: bool = False


@dataclass(frozen=True, slots=True)
class OrderView:
    """Read-only copy of a live order handed to strategies."""

    order_id: int
    side: Side
    price: int
    remaining: int
    sent_ns: int
    cancel_pending: bool


class OrderTracker:
    def __init__(self) -> None:
        self.orders: dict[int, LiveOrder] = {}
        self._views: tuple[OrderView, ...] | None = ()

    def views(self) -> tuple[OrderView, ...]:
        """Frozen snapshot of live orders, rebuilt only after a change."""
        if self._views is None:
            self._views = tuple(
                OrderView(o.order_id, o.side, o.price, o.remaining, o.sent_ns, o.cancel_pending)
                for o in self.orders.values()
            )
        return self._views

    def on_sent(self, order_id: int, place: PlaceOrder, t_ns: int) -> None:
        self.orders[order_id] = LiveOrder(order_id, place.side, place.price, place.qty, t_ns)
        self._views = None

    def on_cancel_sent(self, order_id: int) -> None:
        if order_id in self.orders:
            self.orders[order_id].cancel_pending = True
            self._views = None

    def on_event(self, event: Event) -> None:
        if isinstance(event, (Rejected, Cancelled)):
            if self.orders.pop(event.order_id, None) is not None:
                self._views = None
        elif isinstance(event, Filled):
            for order_id in (event.fill.maker_order_id, event.fill.taker_order_id):
                order = self.orders.get(order_id)
                if order is not None:
                    order.remaining = min(order.remaining, event.remaining)
                    self._views = None
                    if order.remaining <= 0:
                        del self.orders[order_id]

    def open_qty(self, side: Side) -> int:
        return sum(o.remaining for o in self.orders.values() if o.side is side)

    @property
    def open_buy_qty(self) -> int:
        return self.open_qty(Side.BUY)

    @property
    def open_sell_qty(self) -> int:
        return self.open_qty(Side.SELL)

    @property
    def open_count(self) -> int:
        return len(self.orders)

    @property
    def own_best_bid(self) -> int | None:
        """Best own bid that is meant to stay live (orders being cancelled excluded)."""
        return max((o.price for o in self.orders.values()
                    if o.side is Side.BUY and not o.cancel_pending), default=None)

    @property
    def own_best_ask(self) -> int | None:
        return min((o.price for o in self.orders.values()
                    if o.side is Side.SELL and not o.cancel_pending), default=None)

    def live_ids(self) -> list[int]:
        return list(self.orders)
