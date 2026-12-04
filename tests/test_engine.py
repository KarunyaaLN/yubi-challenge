import pytest

from mm.core.types import (
    Accepted, BookTop, CancelAll, Cancelled, CancelOrder, Filled, PlaceOrder,
    Rejected, RejectReason, Side, TradePrint,
)
from mm.exchange.engine import Exchange, FeeSchedule
from mm.sim.clock import Clock


def setup(**latency):
    clock = Clock()
    ex = Exchange(clock, FeeSchedule())
    inbox = {}
    for pid, lat in latency.items():
        inbox[pid] = []
        ex.register(pid, lat, inbox[pid].append)
    return clock, ex, inbox


def test_clock_orders_ties_by_schedule_sequence():
    clock, seen = Clock(), []
    clock.schedule(10, lambda: seen.append(1))
    clock.schedule(10, lambda: seen.append(2))
    clock.schedule(5, lambda: seen.append(0))
    clock.run_until(10)
    assert seen == [0, 1, 2] and clock.now_ns == 10


def test_clock_rejects_past_schedule():
    clock = Clock()
    clock.run_until(100)
    with pytest.raises(ValueError):
        clock.schedule(99, lambda: None)


def test_order_applies_after_latency():
    clock, ex, _ = setup(a=5000)
    ex.send("a", PlaceOrder(Side.BUY, 99, 1))
    clock.run_until(4999)
    assert ex.book.best_bid() is None
    clock.run_until(5000)
    assert ex.book.best_bid() == 99


def test_lower_latency_wins_race():
    clock, ex, inbox = setup(mm=1000, sniper=100)
    oid = ex.send("mm", PlaceOrder(Side.SELL, 101, 1))
    clock.run_until(10_000)
    ex.send("mm", CancelOrder(oid))
    ex.send("sniper", PlaceOrder(Side.BUY, 101, 1, post_only=False, ioc=True))
    clock.run_until(20_000)
    assert any(isinstance(e, Filled) for e in inbox["sniper"])
    assert any(isinstance(e, Rejected) and e.reason is RejectReason.UNKNOWN_ORDER for e in inbox["mm"])


def test_events_delivered_with_recipient_latency():
    clock, ex, inbox = setup(a=10, b=500)
    ex.send("a", PlaceOrder(Side.BUY, 99, 1))  # applies at t=10
    clock.run_until(19)
    assert inbox["a"] == []
    clock.run_until(20)
    assert {type(e) for e in inbox["a"]} == {Accepted, BookTop}
    assert inbox["b"] == []
    clock.run_until(510)
    assert [type(e) for e in inbox["b"]] == [BookTop]


def test_trade_publishes_print_and_both_fills():
    clock, ex, inbox = setup(a=1, b=1)
    seen = []
    ex.add_fill_listener(seen.append)
    ex.send("a", PlaceOrder(Side.SELL, 101, 2))
    clock.run_until(10)
    ex.send("b", PlaceOrder(Side.BUY, 101, 2, post_only=False))
    clock.run_until(20)
    assert len(seen) == 1
    for pid, side in (("a", Side.SELL), ("b", Side.BUY)):
        fills = [e for e in inbox[pid] if isinstance(e, Filled)]
        assert [(f.side, f.remaining) for f in fills] == [(side, 0)]
        assert any(isinstance(e, TradePrint) and e.aggressor is Side.BUY for e in inbox[pid])


def test_cancel_all_cancels_every_open_order():
    clock, ex, inbox = setup(a=1)
    ex.send("a", PlaceOrder(Side.BUY, 99, 1))
    ex.send("a", PlaceOrder(Side.SELL, 101, 1))
    clock.run_until(10)
    ex.send("a", CancelAll())
    clock.run_until(20)
    assert ex.book.open_orders("a") == []
    assert sum(isinstance(e, Cancelled) for e in inbox["a"]) == 2


def test_rejected_post_only_emits_rejected_event():
    clock, ex, inbox = setup(a=1, b=1)
    ex.send("a", PlaceOrder(Side.SELL, 101, 1))
    ex.send("b", PlaceOrder(Side.BUY, 101, 1))
    clock.run_until(10)
    assert [e.reason for e in inbox["b"] if isinstance(e, Rejected)] == [RejectReason.POST_ONLY_CROSS]


def test_cannot_cancel_someone_elses_order():
    clock, ex, inbox = setup(a=1, b=1)
    oid = ex.send("a", PlaceOrder(Side.SELL, 101, 1))
    clock.run_until(5)
    ex.send("b", CancelOrder(oid))
    clock.run_until(10)
    assert ex.book.remaining(oid) == 1


def test_stp_emits_cancelled_to_owner():
    clock, ex, inbox = setup(a=1)
    first = ex.send("a", PlaceOrder(Side.SELL, 101, 3))
    ex.send("a", PlaceOrder(Side.BUY, 101, 1, post_only=False, ioc=True))
    clock.run_until(10)
    assert [(e.order_id, e.qty) for e in inbox["a"] if isinstance(e, Cancelled) and e.order_id == first] == [(first, 3)]


def test_ioc_remainder_reported_cancelled():
    clock, ex, inbox = setup(a=1)
    oid = ex.send("a", PlaceOrder(Side.BUY, 101, 4, post_only=False, ioc=True))
    clock.run_until(10)
    assert [(e.order_id, e.qty) for e in inbox["a"] if isinstance(e, Cancelled)] == [(oid, 4)]
