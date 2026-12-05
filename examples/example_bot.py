"""A minimal outside strategy, as a template for plugging your own bot into the simulator.

Run it against ours:
    mm tournament --seeds 5 --add examples/example_bot.py:ExampleBot
    mm run --scenario configs/toxic.toml --add examples/example_bot.py:ExampleBot --strategy ExampleBot

The contract (mm.agent.interface.Strategy):
  timer_ns              how often on_timer is called, in nanoseconds
  on_event(ev, state)   called on every market/own-order event; return a list of actions
  on_timer(state)       called every timer_ns; return a list of actions
Actions: PlaceOrder(side, price, qty, post_only=True), CancelOrder(order_id), CancelAll().
Prices are integer ticks, quantities integer lots. `state` (MarketState) gives best bid/ask
and sizes excluding your own orders, a reference mid, your position, PnL and live orders.
Everything you return passes the risk gate (position cap, price band, rate limit, no self-cross).
"""
from mm.core.types import CancelOrder, PlaceOrder, Side


class ExampleBot:
    """Quotes 3 ticks either side of the mid, 2 lots each, and refreshes when the mid moves."""

    timer_ns = 200_000_000  # 0.2 s

    def __init__(self, limits=None):
        self.limits = limits

    def on_event(self, event, state):
        return []

    def on_timer(self, state):
        if state.ref_mid is None:
            return []
        bid, ask = int(state.ref_mid) - 3, int(state.ref_mid) + 3
        actions = []
        live = {o.side: o for o in state.live_orders if not o.cancel_pending}
        for side, price in ((Side.BUY, bid), (Side.SELL, ask)):
            order = live.get(side)
            if order is not None and order.price == price:
                continue
            if order is not None:
                actions.append(CancelOrder(order.order_id))
            actions.append(PlaceOrder(side, price, 2))
        return actions
