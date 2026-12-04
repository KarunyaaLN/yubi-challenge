from collections import defaultdict

from hypothesis import given
from hypothesis import strategies as st

from mm.core.types import Order, RejectReason, Side
from mm.exchange.order_book import OrderBook


def o(oid, owner, side, price, qty, **kw):
    return Order(oid, owner, side, price, qty, ts_ns=oid, **kw)


def test_rest_and_top():
    b = OrderBook()
    b.submit(o(1, "a", Side.BUY, 99, 5))
    b.submit(o(2, "b", Side.SELL, 101, 3))
    assert (b.best_bid(), b.best_ask()) == (99, 101)
    assert b.size_at(Side.BUY, 99) == 5
    assert b.depth(Side.SELL, 3) == [(101, 3)]


def test_fill_at_resting_price():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 5))
    r = b.submit(o(2, "b", Side.BUY, 102, 2))
    assert [(f.price, f.qty) for f in r.fills] == [(101, 2)]
    assert r.fills[0].maker_id == "a" and r.fills[0].taker_id == "b"
    assert b.remaining(1) == 3


def test_price_time_priority():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 1))
    b.submit(o(2, "c", Side.SELL, 101, 1))
    r = b.submit(o(3, "b", Side.BUY, 101, 1))
    assert [f.maker_order_id for f in r.fills] == [1]


def test_better_price_first():
    b = OrderBook()
    b.submit(o(1, "a", Side.BUY, 98, 1))
    b.submit(o(2, "c", Side.BUY, 99, 1))
    r = b.submit(o(3, "b", Side.SELL, 90, 2))
    assert [f.price for f in r.fills] == [99, 98]


def test_partial_then_rest():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 3))
    r = b.submit(o(2, "b", Side.BUY, 102, 5))
    assert sum(f.qty for f in r.fills) == 3
    assert r.resting is not None and r.resting.qty == 2
    assert b.best_bid() == 102 and b.best_ask() is None


def test_ioc_never_rests():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 3))
    r = b.submit(o(2, "b", Side.BUY, 102, 5, ioc=True))
    assert r.resting is None and b.best_bid() is None


def test_post_only_cross_rejected():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 3))
    r = b.submit(o(2, "b", Side.BUY, 101, 1, post_only=True))
    assert r.reject is RejectReason.POST_ONLY_CROSS
    assert b.remaining(1) == 3 and b.best_bid() is None


def test_stp_cancels_own_resting():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 4))
    r = b.submit(o(2, "a", Side.BUY, 101, 1))
    assert r.fills == [] and r.stp_cancelled == [(1, 4)]
    assert b.best_bid() == 101 and b.best_ask() is None


def test_cancel_returns_remaining_and_unknown_is_zero():
    b = OrderBook()
    b.submit(o(1, "a", Side.BUY, 99, 5))
    assert b.cancel(1) == 5
    assert b.cancel(1) == 0 and b.cancel(77) == 0
    assert b.best_bid() is None
    assert b.open_orders("a") == []


def test_open_orders_reports_remaining():
    b = OrderBook()
    b.submit(o(1, "a", Side.SELL, 101, 5))
    b.submit(o(2, "b", Side.BUY, 101, 2))
    assert [(x.order_id, x.qty) for x in b.open_orders("a")] == [(1, 3)]


def test_nonpositive_price_and_qty_rejected():
    b = OrderBook()
    assert b.submit(o(1, "a", Side.BUY, 0, 1)).reject is RejectReason.BAD_PRICE
    assert b.submit(o(2, "a", Side.SELL, -5, 1)).reject is RejectReason.BAD_PRICE
    assert b.submit(o(3, "a", Side.BUY, 5, 0)).reject is RejectReason.BAD_QTY


op = st.one_of(
    st.tuples(
        st.just("sub"),
        st.sampled_from("abcd"),
        st.sampled_from([Side.BUY, Side.SELL]),
        st.integers(90, 110),
        st.integers(1, 10),
        st.booleans(),
        st.booleans(),
    ),
    st.tuples(st.just("cancel"), st.integers(0, 60)),
)


@given(st.lists(op, max_size=60))
def test_invariants_hold(ops):
    b = OrderBook()
    submitted, filled, cancelled, orders = {}, defaultdict(int), defaultdict(int), {}
    oid = 0
    for item in ops:
        if item[0] == "sub":
            _, owner, side, price, qty, post, ioc = item
            oid += 1
            order = o(oid, owner, side, price, qty, post_only=post and not ioc, ioc=ioc)
            r = b.submit(order)
            if r.reject:
                continue
            orders[oid], submitted[oid] = order, qty
            for cid, cq in r.stp_cancelled:
                cancelled[cid] += cq
            last_at_price = {}
            for f in r.fills:
                filled[f.maker_order_id] += f.qty
                filled[f.taker_order_id] += f.qty
                assert f.price == orders[f.maker_order_id].price  # resting price
                assert f.maker_id != f.taker_id
                assert f.maker_order_id > last_at_price.get(f.price, 0)  # time priority
                last_at_price[f.price] = f.maker_order_id
            if ioc and r.resting is None:
                cancelled[oid] += qty - filled[oid]
        else:
            cid = item[1]
            q = b.cancel(cid)
            if q:
                cancelled[cid] += q
        bb, ba = b.best_bid(), b.best_ask()
        assert bb is None or ba is None or bb < ba  # never crossed
        for k, n in submitted.items():
            assert filled[k] <= n  # never over-filled
            assert filled[k] + b.remaining(k) + cancelled[k] == n  # conservation
