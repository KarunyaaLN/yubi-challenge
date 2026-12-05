from hypothesis import given
from hypothesis import strategies as st

from mm.core.types import (
    CancelAll, Cancelled, CancelOrder, Fill, Filled, PlaceOrder, Rejected, RejectReason, Side,
)
from mm.risk.gate import RiskGate
from mm.risk.limits import RiskLimits
from mm.risk.tracker import OrderTracker

S = 1_000_000_000
LOOSE = RiskLimits(q_max=20, max_order_qty=10, max_open_orders=50, orders_per_s=1e9, burst=10**9)


class World:
    """Minimal exchange stand-in: instant position updates, delayed order events."""

    def __init__(self, limits=LOOSE):
        self.gate, self.tracker = RiskGate(limits), OrderTracker()
        self.position, self.next_id, self.open, self.pending = 0, 0, {}, []

    def act(self, actions, pnl=0, ref=100.0, now=0):
        approved = self.gate.filter(actions, self.position, pnl, ref, self.tracker, now)
        for a in approved:
            if isinstance(a, PlaceOrder):
                self.next_id += 1
                self.tracker.on_sent(self.next_id, a, now)
                self.open[self.next_id] = [a.side, a.price, a.qty]
            else:
                ids = [a.order_id] if isinstance(a, CancelOrder) else list(self.open)
                for oid in ids:
                    self.tracker.on_cancel_sent(oid)
                    if oid in self.open:
                        qty = self.open.pop(oid)[2]
                        self.pending.append(Cancelled(now, oid, qty))
                    else:
                        self.pending.append(Rejected(now, oid, RejectReason.UNKNOWN_ORDER))
        return approved

    def fill(self, k, qty):
        if not self.open:
            return
        oid = sorted(self.open)[k % len(self.open)]
        side, price, remaining = self.open[oid]
        q = min(qty, remaining)
        self.position += int(side) * q
        self.open[oid][2] -= q
        if self.open[oid][2] == 0:
            del self.open[oid]
        fill = Fill(1, 0, price, q, "me", "x", oid, 0, side.opposite)
        self.pending.append(Filled(0, fill, side, remaining - q))

    def deliver(self):
        if self.pending:
            self.tracker.on_event(self.pending.pop(0))

    def worst_case(self):
        buys = sum(r for s, _, r in self.open.values() if s is Side.BUY)
        sells = sum(r for s, _, r in self.open.values() if s is Side.SELL)
        return self.position + buys, self.position - sells


place = st.builds(
    PlaceOrder, st.sampled_from([Side.BUY, Side.SELL]), st.integers(-5, 400),
    st.integers(-3, 500), st.booleans(), st.booleans(),
)
action = st.one_of(place, st.builds(CancelOrder, st.integers(0, 40)), st.just(CancelAll()))
step = st.one_of(
    st.tuples(st.just("act"), st.lists(action, max_size=6)),
    st.tuples(st.just("fill"), st.tuples(st.integers(0, 20), st.integers(1, 30))),
    st.tuples(st.just("deliver"), st.none()),
)


@given(st.lists(step, max_size=60))
def test_worst_case_position_never_exceeds_limit(steps):
    w = World()
    for kind, arg in steps:
        if kind == "act":
            w.act(arg)
        elif kind == "fill":
            w.fill(*arg)
        else:
            w.deliver()
        hi, lo = w.worst_case()
        assert hi <= LOOSE.q_max and lo >= -LOOSE.q_max
        bids = [p for s, p, _ in w.open.values() if s is Side.BUY]
        asks = [p for s, p, _ in w.open.values() if s is Side.SELL]
        assert not bids or not asks or max(bids) < min(asks)  # own quotes never cross


def test_band_and_size_enforced():
    w = World(RiskLimits(price_band_ticks=10, max_order_qty=5))
    out = w.act([PlaceOrder(Side.BUY, 80, 1), PlaceOrder(Side.BUY, 99, 6), PlaceOrder(Side.BUY, 99, 5)])
    assert [a.qty for a in out] == [5]
    assert w.gate.rejections[RejectReason.RISK_BAND] == 1
    assert w.gate.rejections[RejectReason.RISK_SIZE] == 1


def test_rate_limit_enforced_but_cancels_pass():
    w = World(RiskLimits(orders_per_s=1.0, burst=2, max_open_orders=100))
    out = w.act([PlaceOrder(Side.BUY, 99, 1)] * 5 + [CancelAll()])
    assert sum(isinstance(a, PlaceOrder) for a in out) == 2 and CancelAll() in out
    assert len(w.act([PlaceOrder(Side.BUY, 99, 1)] * 5, now=S)) == 1


def test_max_open_orders():
    w = World(RiskLimits(max_open_orders=3))
    assert len(w.act([PlaceOrder(Side.BUY, 99, 1)] * 5)) == 3


def test_inflight_order_counts_toward_limit():
    w = World(RiskLimits(q_max=10, max_order_qty=10))
    w.act([PlaceOrder(Side.BUY, 99, 10)])
    assert w.act([PlaceOrder(Side.BUY, 99, 1)]) == []
    assert w.gate.rejections[RejectReason.RISK_POSITION] == 1


def test_clips_to_remaining_room():
    w = World(RiskLimits(q_max=10, max_order_qty=10))
    w.position = 7
    assert [a.qty for a in w.act([PlaceOrder(Side.BUY, 99, 10)])] == [3]


def test_no_reference_rejects_places():
    w = World()
    assert w.act([PlaceOrder(Side.BUY, 99, 1)], ref=None) == []
    assert w.gate.rejections[RejectReason.NO_REFERENCE] == 1


def test_kill_switch_cancels_all_and_only_allows_reducing():
    w = World(RiskLimits(q_max=20, max_drawdown_subticks=1000))
    w.position = 4
    w.act([PlaceOrder(Side.BUY, 99, 1)], pnl=500)
    out = w.act([PlaceOrder(Side.BUY, 99, 1)], pnl=-600)  # drawdown 1100 from the peak
    assert out == [CancelAll()] and w.gate.killed
    out = w.act([PlaceOrder(Side.BUY, 99, 1), PlaceOrder(Side.SELL, 101, 10)], pnl=10_000)
    assert out == [PlaceOrder(Side.SELL, 101, 4)]  # clipped to flatten, never reverse
    assert w.act([PlaceOrder(Side.SELL, 101, 1)]) == []  # already enough resting to flatten
    w.position = 0
    assert w.act([PlaceOrder(Side.SELL, 101, 1)]) == []


def test_order_may_cross_own_quote_cancelled_earlier_in_same_batch():
    w = World()
    w.act([PlaceOrder(Side.BUY, 99, 1), PlaceOrder(Side.SELL, 101, 1)])
    old_ask = max(w.open)
    out = w.act([CancelOrder(old_ask), PlaceOrder(Side.BUY, 101, 1), PlaceOrder(Side.SELL, 103, 1)])
    assert PlaceOrder(Side.BUY, 101, 1) in out
    w2 = World()
    w2.act([PlaceOrder(Side.BUY, 99, 1), PlaceOrder(Side.SELL, 101, 1)])
    old_ask = max(w2.open)
    out = w2.act([PlaceOrder(Side.BUY, 101, 1), CancelOrder(old_ask)])  # cancel comes too late
    assert PlaceOrder(Side.BUY, 101, 1) not in out


def test_order_views_are_frozen_and_refresh_after_changes():
    import pytest
    from dataclasses import FrozenInstanceError
    t = OrderTracker()
    t.on_sent(1, PlaceOrder(Side.BUY, 99, 5), 0)
    views = t.views()
    with pytest.raises(FrozenInstanceError):
        views[0].remaining = 0
    assert t.views() is views  # cached while nothing changes
    t.on_cancel_sent(1)
    assert t.views()[0].cancel_pending and not views[0].cancel_pending
    fill = Fill(1, 0, 99, 2, "me", "x", 1, 0, Side.SELL)
    t.on_event(Filled(0, fill, Side.BUY, 3))
    assert t.views()[0].remaining == 3
    t.on_event(Cancelled(0, 1, 3))
    assert t.views() == ()
