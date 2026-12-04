"""Core value types. Prices are integer ticks, quantities integer lots, cash integer sub-ticks."""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Union

SUBTICKS_PER_TICK = 100


class Side(IntEnum):
    BUY = 1
    SELL = -1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


@dataclass(frozen=True, slots=True)
class Order:
    order_id: int
    owner: str
    side: Side
    price: int
    qty: int
    ts_ns: int
    post_only: bool = False
    ioc: bool = False


@dataclass(frozen=True, slots=True)
class Fill:
    fill_id: int
    ts_ns: int
    price: int
    qty: int
    maker_id: str
    taker_id: str
    maker_order_id: int
    taker_order_id: int
    taker_side: Side


@dataclass(frozen=True, slots=True)
class PlaceOrder:
    side: Side
    price: int
    qty: int
    post_only: bool = True
    ioc: bool = False


@dataclass(frozen=True, slots=True)
class CancelOrder:
    order_id: int


@dataclass(frozen=True, slots=True)
class CancelAll:
    pass


Action = Union[PlaceOrder, CancelOrder, CancelAll]


class RejectReason(StrEnum):
    BAD_PRICE = "bad_price"
    BAD_QTY = "bad_qty"
    POST_ONLY_CROSS = "post_only_cross"
    UNKNOWN_ORDER = "unknown_order"
    RISK_POSITION = "risk_position"
    RISK_SIZE = "risk_size"
    RISK_OPEN_ORDERS = "risk_open_orders"
    RISK_RATE = "risk_rate"
    RISK_BAND = "risk_band"
    RISK_CROSS = "risk_cross"
    RISK_KILLED = "risk_killed"
    NO_REFERENCE = "no_reference"


@dataclass(frozen=True, slots=True)
class BookTop:
    ts_ns: int
    best_bid: int | None
    best_ask: int | None
    bid_size: int
    ask_size: int
    bids: tuple[tuple[int, int], ...] = ()  # top levels as (price, size), best first
    asks: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class TradePrint:
    ts_ns: int
    price: int
    qty: int
    aggressor: Side


@dataclass(frozen=True, slots=True)
class Accepted:
    ts_ns: int
    order: Order


@dataclass(frozen=True, slots=True)
class Rejected:
    ts_ns: int
    order_id: int
    reason: RejectReason


@dataclass(frozen=True, slots=True)
class Cancelled:
    ts_ns: int
    order_id: int
    qty: int


@dataclass(frozen=True, slots=True)
class Filled:
    ts_ns: int
    fill: Fill
    side: Side
    remaining: int


@dataclass(frozen=True, slots=True)
class Timer:
    ts_ns: int


Event = Union[BookTop, TradePrint, Accepted, Rejected, Cancelled, Filled, Timer]
