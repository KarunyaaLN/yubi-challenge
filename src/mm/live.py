"""Live sessions: advance a scenario 0.1 s at a time and describe the market after each step.

Used by the dashboard's Live view. Pausing, changing speed and injecting a flash crash act on
a running session; without an injected crash, a live session trades exactly like the batch run
of the same configuration (same fill-log hash).
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import astuple

from mm.agent.baselines import STRATEGIES
from mm.analytics.metrics import compute_metrics
from mm.core.types import SUBTICKS_PER_TICK, Side
from mm.playground import RIVALS, PlaygroundRequest
from mm.runner.scenario import build_scenario

STEP_NS = 100_000_000
LEVELS = 10
MAX_TRADES_PER_FRAME = 60


class LiveSession:
    def __init__(self, req: PlaygroundRequest) -> None:
        self.req = req
        self.id = uuid.uuid4().hex
        self.pid = req.strategy
        keys = [req.strategy] + ([k for k in RIVALS if k != req.strategy] if req.rivals else [])
        self.keys = keys
        self.sim = build_scenario(req.cfg, {k: STRATEGIES[k] for k in keys})
        self.adapter = next(a for a in self.sim.adapters if a.pid == self.pid)
        self.paused = False
        self.speed = 1.0
        self._seen_fills = 0
        self._seen_journal = 0
        self._events: list[str] = []
        self._killed_reported = False
        self._finished = None

    # -- controls ---------------------------------------------------------------------
    @property
    def done(self) -> bool:
        return self.sim.done

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def set_speed(self, speed: float) -> None:
        self.speed = min(max(float(speed), 0.25), 50.0)

    def inject_crash(self, ticks: float = 40.0) -> None:
        """Drop the true value by `ticks` from now on; snipers react at once, as for any jump."""
        path = self.sim.result.fundamental
        now = self.sim.now_ns
        i = min(now // path.dt_ns, len(path.values) - 1)
        path.values[i:] = (path.values[i:] - ticks).clip(min=1.0)
        path.jump_times_ns.append(now)
        clock = self.sim.clock
        for participant in self.sim.participants:
            if participant.kind == "sniper":
                clock.schedule(now, participant._snipe)
        self._events.append(f"Injected flash crash: true value −{ticks:g} ticks")

    # -- stepping ---------------------------------------------------------------------
    def step(self) -> dict | None:
        if self.paused or self.done:
            return None
        self.sim.run_until(self.sim.now_ns + STEP_NS)
        return self.frame()

    def frame(self) -> dict:
        sim, book, adapter = self.sim, self.sim.exchange.book, self.adapter
        now = sim.now_ns
        own: dict[int, int] = {}
        for order in book.open_orders(self.pid):
            own[order.price] = own.get(order.price, 0) + order.qty

        def levels(side: Side) -> list[list[int]]:
            return [[p, q, min(own.get(p, 0), q)] for p, q in book.depth(side, LEVELS)]

        bids, asks = levels(Side.BUY), levels(Side.SELL)
        fills = sim.result.fills
        kinds = {pid: (pid if kind == "mm" else kind) for pid, kind in sim.result.kinds.items()}
        new = fills[self._seen_fills:]
        self._seen_fills = len(fills)
        trades = [{
            "t": round(f.ts_ns / 1e9, 3), "price": f.price, "qty": f.qty,
            "side": "buy" if f.taker_side is Side.BUY else "sell",
            "taker": kinds.get(f.taker_id, "?"), "maker": kinds.get(f.maker_id, "?"),
            "ours": self.pid in (f.maker_id, f.taker_id),
        } for f in new][-MAX_TRADES_PER_FRAME:]

        journal = getattr(adapter.strategy, "journal", [])
        events = self._events + [text for _, text in journal[self._seen_journal:]]
        self._seen_journal, self._events = len(journal), []
        if adapter.gate.killed and not self._killed_reported:
            events.append("Drawdown limit hit: kill switch, flatten only")
            self._killed_reported = True

        state = adapter.state()
        toxicity = getattr(adapter.strategy, "toxicity", None)
        return {
            "t": round(now / 1e9, 3),
            "duration": sim.cfg.duration_s,
            "value": round(sim.result.fundamental.value_at(now), 2),
            "mid": (bids[0][0] + asks[0][0]) / 2 if bids and asks else None,
            "bids": bids, "asks": asks,
            "our_bid": adapter.tracker.own_best_bid, "our_ask": adapter.tracker.own_best_ask,
            "position": adapter.position,
            "pnl": round(state.pnl_subticks / SUBTICKS_PER_TICK, 1),
            "alpha": round(toxicity.alpha, 3) if toxicity is not None else None,
            "q_max": sim.cfg.risk.q_max,
            "trades": trades, "events": events,
            "done": sim.done,
        }

    def summary(self) -> dict:
        """Final per-strategy figures (valid once the session is done)."""
        if self._finished is None:
            self._finished = self.sim.finish()
        result = self._finished
        metrics = {k: compute_metrics(result, k) for k in self.keys}
        digest = hashlib.sha256()
        for fill in result.fills:
            digest.update(repr(astuple(fill)).encode())
        return {
            "pnl": {k: round(m.pnl_ticks, 1) for k, m in metrics.items()},
            "max_drawdown": {k: round(m.max_drawdown_ticks, 1) for k, m in metrics.items()},
            "peak_inventory": {k: m.inv_max_abs for k, m in metrics.items()},
            "lots_filled": {k: m.lots for k, m in metrics.items()},
            "fill_log_hash": digest.hexdigest()[:16],
        }
