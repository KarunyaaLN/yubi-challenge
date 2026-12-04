from hypothesis import given
from hypothesis import strategies as st

from mm.accounting.ledger import Ledger
from mm.core.types import Fill, Side, SUBTICKS_PER_TICK
from mm.exchange.engine import FeeSchedule


def fill(n, price, qty, maker, taker, taker_side):
    return Fill(n, n, price, qty, maker, taker, n, n + 1000, taker_side)


def test_single_fill_cash_and_position():
    L = Ledger(FeeSchedule(maker_subticks=0, taker_subticks=20))
    L.on_fill(fill(1, 101, 3, "m", "t", Side.BUY))
    assert (L.position("t"), L.cash("t")) == (3, -(30300 + 60))
    assert (L.position("m"), L.cash("m")) == (-3, 30300)
    assert L.exchange_fees() == 60 and L.fees_paid("t") == 60


def test_average_cost_realized_pnl():
    L = Ledger(FeeSchedule(0, 0))
    L.on_fill(fill(1, 100, 2, "x", "a", Side.BUY))
    L.on_fill(fill(2, 102, 2, "x", "a", Side.BUY))
    L.on_fill(fill(3, 103, 4, "x", "a", Side.SELL))
    assert L.realized_pnl("a") == (103 * 4 - 404) * SUBTICKS_PER_TICK
    assert L.position("a") == 0 and L.pnl("a", 999) == L.realized_pnl("a")


def test_realized_pnl_when_position_flips():
    L = Ledger(FeeSchedule(0, 0))
    L.on_fill(fill(1, 100, 2, "x", "a", Side.BUY))
    L.on_fill(fill(2, 105, 5, "x", "a", Side.SELL))  # close 2 (+10), open short 3 @105
    L.on_fill(fill(3, 101, 3, "x", "a", Side.BUY))  # close short (+12)
    assert L.realized_pnl("a") == (10 + 12) * SUBTICKS_PER_TICK


fills_st = st.lists(
    st.tuples(
        st.integers(1, 200), st.integers(1, 20),
        st.permutations("abcd"), st.sampled_from([Side.BUY, Side.SELL]),
    ),
    max_size=50,
)


@given(fills_st)
def test_zero_sum_and_reconciles(raw):
    L = Ledger(FeeSchedule(-5, 20))
    cash = pos = 0
    for n, (price, qty, who, side) in enumerate(raw, 1):
        maker, taker = who[0], who[1]
        L.on_fill(fill(n, price, qty, maker, taker, side))
        if "a" in (maker, taker):
            mine = side if taker == "a" else side.opposite
            fee = (20 if taker == "a" else -5) * qty
            pos += int(mine) * qty
            cash += -int(mine) * price * qty * SUBTICKS_PER_TICK - fee
    assert sum(L.position(p) for p in L.pids()) == 0
    assert sum(L.cash(p) for p in L.pids()) + L.exchange_fees() == 0
    assert (L.position("a"), L.cash("a")) == (pos, cash)
