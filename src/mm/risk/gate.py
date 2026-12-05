"""Pre-trade risk gate. It can reject or clip an action, never add risk.

Invariants enforced here, whatever the strategy does:
  * position + all live buy quantity <= q_max (and the sell mirror),
  * own quotes never cross, orders stay inside the price band and rate limit,
  * after the drawdown kill switch, only orders that flatten the position pass.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

from mm.core.types import Action, CancelAll, CancelOrder, PlaceOrder, RejectReason, Side
from mm.risk.limits import RiskLimits
from mm.risk.tracker import OrderTracker


class RiskGate:
    def __init__(self, limits: RiskLimits) -> None:
        self.limits = limits
        self.killed = False
        self.killed_ns: int | None = None
        self.rejections: Counter[RejectReason] = Counter()
        self._peak_pnl = 0
        self._tokens = float(limits.burst)
        self._last_ns = 0

    def filter(
        self, actions: list[Action], position: int, pnl_subticks: int, ref_mid: float | None,
        tracker: OrderTracker, now_ns: int,
    ) -> list[Action]:
        limits = self.limits
        self._tokens = min(
            float(limits.burst),
            self._tokens + (now_ns - self._last_ns) / 1e9 * limits.orders_per_s,
        )
        self._last_ns = now_ns

        approved: list[Action] = []
        self._peak_pnl = max(self._peak_pnl, pnl_subticks)
        if not self.killed and self._peak_pnl - pnl_subticks > limits.max_drawdown_subticks:
            self.killed = True
            self.killed_ns = now_ns
            approved.append(CancelAll())

        if not any(isinstance(a, PlaceOrder) for a in actions):
            return approved + list(actions)  # only cancels (or nothing): always allowed

        # live exposure, extended with whatever this batch has already approved
        open_qty = {s: tracker.open_qty(s) for s in Side}
        count = tracker.open_count
        # Orders whose cancel was sent earlier (or earlier in this batch) reach the exchange
        # first (same latency, FIFO), so they cannot be crossed by a later order.
        leaving = {o.order_id for o in tracker.orders.values() if o.cancel_pending}
        new_prices: dict[Side, list[int]] = {Side.BUY: [], Side.SELL: []}  # approved this batch
        best_bid, best_ask = self._own_best(tracker, leaving, new_prices)

        for action in actions:
            if not isinstance(action, PlaceOrder):
                approved.append(action)  # cancels only reduce risk: always allowed
                if isinstance(action, CancelAll):
                    leaving.update(tracker.orders)
                else:
                    leaving.add(action.order_id)
                best_bid, best_ask = self._own_best(tracker, leaving, new_prices)
                continue
            qty, reason = self._check(
                action, position, ref_mid, open_qty[action.side], count, best_bid, best_ask
            )
            if reason is not None:
                self.rejections[reason] += 1
                continue
            self._tokens -= 1.0
            count += 1
            open_qty[action.side] += qty
            new_prices[action.side].append(action.price)
            best_bid, best_ask = self._own_best(tracker, leaving, new_prices)
            approved.append(replace(action, qty=qty))
        return approved

    @staticmethod
    def _own_best(tracker, leaving, new_prices):
        """Own best bid/ask among orders staying live plus those approved in this batch."""
        staying = [o for o in tracker.orders.values() if o.order_id not in leaving]
        bids = [o.price for o in staying if o.side is Side.BUY] + new_prices[Side.BUY]
        asks = [o.price for o in staying if o.side is Side.SELL] + new_prices[Side.SELL]
        return max(bids, default=None), min(asks, default=None)

    def _check(
        self, order: PlaceOrder, position: int, ref_mid: float | None, open_same_side: int,
        count: int, best_bid: int | None, best_ask: int | None,
    ) -> tuple[int, RejectReason | None]:
        limits = self.limits
        if order.qty <= 0:
            return 0, RejectReason.BAD_QTY
        if order.price <= 0:
            return 0, RejectReason.BAD_PRICE
        if order.qty > limits.max_order_qty:
            return 0, RejectReason.RISK_SIZE
        if count >= limits.max_open_orders:
            return 0, RejectReason.RISK_OPEN_ORDERS
        if self._tokens < 1.0:
            return 0, RejectReason.RISK_RATE
        if ref_mid is None:
            return 0, RejectReason.NO_REFERENCE
        if abs(order.price - ref_mid) > limits.price_band_ticks:
            return 0, RejectReason.RISK_BAND
        if order.side is Side.BUY and best_ask is not None and order.price >= best_ask:
            return 0, RejectReason.RISK_CROSS
        if order.side is Side.SELL and best_bid is not None and order.price <= best_bid:
            return 0, RejectReason.RISK_CROSS

        signed_position = int(order.side) * position  # positive = already on this side
        if self.killed:
            room = -signed_position - open_same_side  # may flatten, never reverse
            if room <= 0:
                return 0, RejectReason.RISK_KILLED
        else:
            room = limits.q_max - signed_position - open_same_side
            if room <= 0:
                return 0, RejectReason.RISK_POSITION
        return min(order.qty, room), None
