from dataclasses import FrozenInstanceError

import pytest

from mm.core.types import Order, PlaceOrder, Side, SUBTICKS_PER_TICK


def test_side_opposite():
    assert Side.BUY.opposite is Side.SELL
    assert Side.SELL.opposite is Side.BUY


def test_order_is_immutable():
    o = Order(1, "a", Side.BUY, 100, 5, 0)
    with pytest.raises(FrozenInstanceError):
        o.qty = 6


def test_place_order_defaults_post_only():
    assert PlaceOrder(Side.BUY, 100, 1).post_only is True


def test_subticks_constant():
    assert SUBTICKS_PER_TICK == 100
