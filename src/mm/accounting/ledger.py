"""Integer ledger. Cash, fees and PnL are in sub-ticks, so identities hold exactly."""
from __future__ import annotations

from dataclasses import dataclass

from mm.core.types import Fill, Side, SUBTICKS_PER_TICK
from mm.exchange.engine import FeeSchedule


@dataclass(slots=True)
class _Account:
    position: int = 0
    cash: int = 0
    fees: int = 0
    open_cost: int = 0  # signed cost basis of the open position, sub-ticks
    realized: int = 0   # average-cost realised PnL, before fees


class Ledger:
    def __init__(self, fees: FeeSchedule) -> None:
        self._fees = fees
        self._accounts: dict[str, _Account] = {}
        self._exchange_fees = 0

    def on_fill(self, fill: Fill) -> None:
        self._apply(fill.maker_id, fill.taker_side.opposite, fill, self._fees.maker_subticks)
        self._apply(fill.taker_id, fill.taker_side, fill, self._fees.taker_subticks)

    def _apply(self, pid: str, side: Side, fill: Fill, fee_per_lot: int) -> None:
        acct = self._accounts.setdefault(pid, _Account())
        price = fill.price * SUBTICKS_PER_TICK
        signed = int(side) * fill.qty
        fee = fee_per_lot * fill.qty
        acct.cash -= signed * price + fee
        acct.fees += fee
        self._exchange_fees += fee

        if acct.position * signed < 0:  # reducing (possibly flipping)
            closing = min(abs(signed), abs(acct.position))
            sign = 1 if acct.position > 0 else -1
            # integer share of the cost basis; the rounding remainder stays on the open lots
            cost = acct.open_cost * closing // abs(acct.position)
            acct.realized += sign * closing * price - cost
            acct.open_cost -= cost
            acct.position -= sign * closing
            signed += sign * closing
        acct.position += signed
        acct.open_cost += signed * price

    def position(self, pid: str) -> int:
        return self._accounts[pid].position if pid in self._accounts else 0

    def cash(self, pid: str) -> int:
        return self._accounts[pid].cash if pid in self._accounts else 0

    def fees_paid(self, pid: str) -> int:
        return self._accounts[pid].fees if pid in self._accounts else 0

    def realized_pnl(self, pid: str) -> int:
        return self._accounts[pid].realized if pid in self._accounts else 0

    def exchange_fees(self) -> int:
        return self._exchange_fees

    def pnl(self, pid: str, mark_tick: float) -> int:
        """Mark-to-market PnL in sub-ticks (fees included)."""
        return self.cash(pid) + round(self.position(pid) * mark_tick * SUBTICKS_PER_TICK)

    def pids(self) -> list[str]:
        return list(self._accounts)
