"""Price-time priority limit order book for one instrument (integer ticks and lots).

Each side is a dict of price -> FIFO queue plus a sorted price list. Cancels are lazy:
the entry's remaining quantity is zeroed (O(1)) and dead entries are dropped when they
reach the front of their queue.
"""
from __future__ import annotations

from bisect import bisect_left, insort
from collections import deque
from dataclasses import dataclass, field, replace

from mm.core.types import Fill, Order, RejectReason, Side


@dataclass(slots=True)
class _Entry:
    order: Order
    remaining: int


@dataclass(slots=True)
class SubmitResult:
    fills: list[Fill] = field(default_factory=list)
    resting: Order | None = None
    stp_cancelled: list[tuple[int, int]] = field(default_factory=list)
    reject: RejectReason | None = None


class _BookSide:
    def __init__(self, side: Side) -> None:
        self.side = side
        self.levels: dict[int, deque[_Entry]] = {}
        self.live_qty: dict[int, int] = {}
        self.prices: list[int] = []  # ascending; only prices with live quantity

    def best(self) -> int | None:
        if not self.prices:
            return None
        return self.prices[-1] if self.side is Side.BUY else self.prices[0]

    def add(self, entry: _Entry) -> None:
        price = entry.order.price
        if price not in self.levels:
            self.levels[price] = deque()
            self.live_qty[price] = 0
            insort(self.prices, price)
        self.levels[price].append(entry)
        self.live_qty[price] += entry.remaining

    def reduce(self, price: int, qty: int) -> None:
        self.live_qty[price] -= qty
        if self.live_qty[price] == 0:
            del self.levels[price]
            del self.live_qty[price]
            del self.prices[bisect_left(self.prices, price)]

    def front(self, price: int) -> _Entry:
        queue = self.levels[price]
        while queue[0].remaining == 0:
            queue.popleft()
        return queue[0]


class OrderBook:
    def __init__(self) -> None:
        self._sides = {Side.BUY: _BookSide(Side.BUY), Side.SELL: _BookSide(Side.SELL)}
        self._index: dict[int, _Entry] = {}
        self._by_owner: dict[str, dict[int, _Entry]] = {}
        self._fill_seq = 0

    # -- queries -----------------------------------------------------------
    def best_bid(self) -> int | None:
        return self._sides[Side.BUY].best()

    def best_ask(self) -> int | None:
        return self._sides[Side.SELL].best()

    def size_at(self, side: Side, price: int) -> int:
        return self._sides[side].live_qty.get(price, 0)

    def depth(self, side: Side, levels: int) -> list[tuple[int, int]]:
        book_side = self._sides[side]
        prices = book_side.prices[::-1] if side is Side.BUY else book_side.prices
        return [(p, book_side.live_qty[p]) for p in prices[:levels]]

    def remaining(self, order_id: int) -> int:
        entry = self._index.get(order_id)
        return entry.remaining if entry else 0

    def open_orders(self, owner: str) -> list[Order]:
        return [replace(e.order, qty=e.remaining) for e in self._by_owner.get(owner, {}).values()]

    # -- mutations ---------------------------------------------------------
    def cancel(self, order_id: int) -> int:
        entry = self._index.get(order_id)
        if entry is None:
            return 0
        qty = entry.remaining
        self._drop(entry, qty)
        return qty

    def submit(self, order: Order) -> SubmitResult:
        result = SubmitResult()
        if order.price <= 0:
            result.reject = RejectReason.BAD_PRICE
            return result
        if order.qty <= 0:
            result.reject = RejectReason.BAD_QTY
            return result
        opposite = self._sides[order.side.opposite]
        if order.post_only and self._crosses(order, opposite.best()):
            result.reject = RejectReason.POST_ONLY_CROSS
            return result

        remaining = order.qty
        while remaining and self._crosses(order, opposite.best()):
            price = opposite.best()
            maker = opposite.front(price)
            if maker.order.owner == order.owner:  # self-trade prevention: cancel oldest
                result.stp_cancelled.append((maker.order.order_id, maker.remaining))
                self._drop(maker, maker.remaining)
                continue
            qty = min(remaining, maker.remaining)
            self._fill_seq += 1
            result.fills.append(
                Fill(
                    self._fill_seq, order.ts_ns, price, qty,
                    maker.order.owner, order.owner,
                    maker.order.order_id, order.order_id, order.side,
                )
            )
            remaining -= qty
            self._drop(maker, qty)

        if remaining and not order.ioc:
            entry = _Entry(order, remaining)
            self._sides[order.side].add(entry)
            self._index[order.order_id] = entry
            self._by_owner.setdefault(order.owner, {})[order.order_id] = entry
            result.resting = replace(order, qty=remaining)
        return result

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _crosses(order: Order, opposite_best: int | None) -> bool:
        if opposite_best is None:
            return False
        if order.side is Side.BUY:
            return order.price >= opposite_best
        return order.price <= opposite_best

    def _drop(self, entry: _Entry, qty: int) -> None:
        order = entry.order
        entry.remaining -= qty
        self._sides[order.side].reduce(order.price, qty)
        if entry.remaining == 0:
            del self._index[order.order_id]
            del self._by_owner[order.owner][order.order_id]
