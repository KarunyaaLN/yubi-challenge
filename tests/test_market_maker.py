from mm.agent.baselines import STRATEGIES
from mm.agent.interface import MarketState, SimAdapter
from mm.agent.market_maker import MarketMaker, MMConfig
from mm.accounting.ledger import Ledger
from mm.core.types import CancelOrder, Filled, PlaceOrder, RejectReason, Side
from mm.exchange.engine import Exchange, FeeSchedule
from mm.risk.gate import RiskGate
from mm.risk.limits import RiskLimits
from mm.risk.tracker import LiveOrder
from mm.runner.scenario import preset_config, run_scenario
from mm.sim.clock import Clock

S = 1_000_000_000
LIMITS = RiskLimits()


def state(now=S, position=0, live=(), mid=10_000.0):
    return MarketState(now, 9998, 10002, 5, 5, mid, None, position, 0, tuple(live))


def places(actions):
    return [a for a in actions if isinstance(a, PlaceOrder)]


def positions_over_time(result, pid):
    pos, series = 0, []
    for f in result.fills:
        if pid in (f.maker_id, f.taker_id):
            side = f.taker_side if f.taker_id == pid else f.taker_side.opposite
            pos += int(side) * f.qty
            series.append((f.ts_ns, pos))
    return series


def test_registry_has_all_strategies():
    assert set(STRATEGIES) == {"glft_tox", "glft_plain", "fixed", "penny"}


def test_quotes_both_sides_around_mid():
    out = places(MarketMaker(MMConfig(), LIMITS).on_timer(state()))
    prices = {a.side: a.price for a in out}
    assert prices[Side.BUY] < 10_000 < prices[Side.SELL]
    assert all(a.post_only for a in out)


def test_requote_only_on_change():
    mm = MarketMaker(MMConfig(), LIMITS)
    first = places(mm.on_timer(state()))
    live = [LiveOrder(i, a.side, a.price, a.qty, 0) for i, a in enumerate(first, 1)]
    assert mm.on_timer(state(now=S + S // 10, live=live)) == []


def test_withdraws_adding_side_on_high_toxicity_then_returns():
    mm = MarketMaker(MMConfig(), LIMITS)
    for i in range(80):
        mm.toxicity.on_fill(i * S, Side.BUY, 10_000, 10_000.0)
        mm.toxicity.on_mid((i + 1) * S, 9_990.0, 1.0)
    assert mm.toxicity.alpha > mm.cfg.withdraw_alpha
    sides = {a.side for a in places(mm.on_timer(state(now=81 * S, position=10)))}
    assert sides == {Side.SELL}  # long and toxic: only reduce
    assert places(mm.on_timer(state(now=82 * S))) == []  # flat and toxic: stay out
    sides = {a.side for a in places(mm.on_timer(state(now=600 * S)))}
    assert sides == {Side.BUY, Side.SELL}


def test_no_quotes_without_reference():
    clock = Clock()
    exchange, ledger = Exchange(clock, FeeSchedule()), Ledger(FeeSchedule())
    exchange.add_fill_listener(ledger.on_fill)
    SimAdapter("mm", exchange, ledger, MarketMaker(MMConfig(), LIMITS), RiskGate(LIMITS), clock,
               latency_ns=1000, end_ns=60 * S)
    exchange.register("lp", 1000, lambda e: None)
    clock.run_until(30 * S)
    assert exchange.book.open_orders("mm") == []
    exchange.send("lp", PlaceOrder(Side.BUY, 9990, 5))
    exchange.send("lp", PlaceOrder(Side.SELL, 10010, 5))
    clock.run_until(31 * S)
    mine = exchange.book.open_orders("mm")
    assert {o.side for o in mine} == {Side.BUY, Side.SELL}
    # the agent's own orders must not become its reference price
    assert all(9990 < o.price < 10010 for o in mine)
    clock.run_until(40 * S)
    assert [o.price for o in exchange.book.open_orders("mm")] == [o.price for o in mine]


def test_inventory_mean_reverts():
    r = run_scenario(preset_config("calm", seed=3, duration_s=300), {"mm": STRATEGIES["glft_tox"]})
    series = positions_over_time(r, "mm")
    assert len(series) > 50
    mean = sum(p for _, p in series) / len(series)
    assert abs(mean) < LIMITS.q_max / 4


def test_run_with_agent_is_deterministic():
    cfg = preset_config("toxic", seed=9, duration_s=20)
    a = run_scenario(cfg, {"mm": STRATEGIES["glft_tox"]})
    b = run_scenario(cfg, {"mm": STRATEGIES["glft_tox"]})
    assert a.fill_log_hash == b.fill_log_hash
    assert a.decision_ns["mm"] and "mm" in a.gate_stats


class _Mutator:
    """Hostile strategy: zeroes the live orders it is shown, then keeps bidding."""
    timer_ns = 100_000_000

    def on_event(self, event, state):
        return []

    def on_timer(self, state):
        for order in state.live_orders:
            try:
                order.remaining = 0
            except AttributeError:
                pass
        if state.ref_mid is None:
            return []
        return [PlaceOrder(Side.BUY, int(state.ref_mid) + 20, 10, post_only=False)]


def test_strategy_cannot_breach_cap_by_mutating_its_view():
    r = run_scenario(preset_config("trending", seed=1, duration_s=30), {"x": lambda limits: _Mutator()})
    assert max(abs(p) for _, p in positions_over_time(r, "x")) <= LIMITS.q_max


def _adapter_world(strategy):
    clock = Clock()
    exchange, ledger = Exchange(clock, FeeSchedule()), Ledger(FeeSchedule())
    exchange.add_fill_listener(ledger.on_fill)
    adapter = SimAdapter("mm", exchange, ledger, strategy, RiskGate(LIMITS), clock,
                         latency_ns=1_000_000, end_ns=600 * S)
    exchange.register("lp", 1000, lambda e: None)
    exchange.register("taker", 1000, lambda e: None)
    return clock, exchange, adapter


def test_stops_quoting_when_external_book_empties_and_resumes():
    clock, exchange, _ = _adapter_world(MarketMaker(MMConfig(), LIMITS))
    ids = [exchange.send("lp", PlaceOrder(Side.BUY, 9990, 5)),
           exchange.send("lp", PlaceOrder(Side.SELL, 10010, 5))]
    clock.run_until(5 * S)
    assert exchange.book.open_orders("mm")
    for oid in ids:
        exchange.send("lp", CancelOrder(oid))
    for k in range(40):  # a taker keeps lifting whatever is offered
        clock.run_until((6 + k) * S)
        ask = exchange.book.best_ask()
        if ask is not None:
            exchange.send("taker", PlaceOrder(Side.BUY, ask, 5, post_only=False, ioc=True))
    clock.run_until(50 * S)
    assert exchange.book.open_orders("mm") == []
    exchange.send("lp", PlaceOrder(Side.BUY, 9990, 5))
    exchange.send("lp", PlaceOrder(Side.SELL, 10010, 5))
    clock.run_until(52 * S)
    mine = exchange.book.open_orders("mm")
    assert Side.BUY in {o.side for o in mine}  # short after the lifts: the reducing side returns
    assert all(o.price < 10010 for o in mine if o.side is Side.BUY)  # passive vs external ask
    assert all(o.price > 9990 for o in mine if o.side is Side.SELL)


class _Recorder:
    timer_ns = 100_000  # looks often enough to land inside the 1 ms reporting delay

    def __init__(self):
        self.position_seen, self.filled = [], 0

    def on_event(self, event, state):
        if isinstance(event, Filled):
            self.filled += int(event.side) * event.fill.qty
        self.position_seen.append((state.position, self.filled))
        return []

    def on_timer(self, state):
        self.position_seen.append((state.position, self.filled))
        return [] if state.live_orders else [PlaceOrder(Side.SELL, 10005, 5)]


def test_position_only_reflects_fills_already_reported():
    rec = _Recorder()
    clock, exchange, _ = _adapter_world(rec)
    exchange.send("lp", PlaceOrder(Side.BUY, 9990, 5))
    exchange.send("lp", PlaceOrder(Side.SELL, 10010, 5))
    clock.run_until(1 * S)
    exchange.send("taker", PlaceOrder(Side.BUY, 10005, 3, post_only=False, ioc=True))
    clock.run_until(2 * S)
    assert rec.filled == -3
    assert all(pos == seen for pos, seen in rec.position_seen)


def test_losing_the_reference_does_not_trip_the_kill_switch():
    clock, exchange, adapter = _adapter_world(MarketMaker(MMConfig(), LIMITS))
    ids = [exchange.send("lp", PlaceOrder(Side.BUY, 9990, 5)),
           exchange.send("lp", PlaceOrder(Side.SELL, 10010, 5))]
    clock.run_until(5 * S)
    exchange.send("taker", PlaceOrder(Side.BUY, 10009, 5, post_only=False, ioc=True))
    clock.run_until(6 * S)
    assert adapter.position < 0
    for oid in ids:
        exchange.send("lp", CancelOrder(oid))
    clock.run_until(30 * S)
    exchange.send("lp", PlaceOrder(Side.BUY, 9990, 5))
    exchange.send("lp", PlaceOrder(Side.SELL, 10010, 5))
    clock.run_until(32 * S)
    assert not adapter.gate.killed


def test_requote_sends_all_cancels_before_any_new_order():
    mm = MarketMaker(MMConfig(), LIMITS)
    first = places(mm.on_timer(state()))
    live = [LiveOrder(i, a.side, a.price, a.qty, 0) for i, a in enumerate(first, 1)]
    moved = mm.on_timer(MarketState(2 * S, 10004, 10008, 5, 5, 10_006.0, None, 0, 0, tuple(live)))
    kinds = [type(a).__name__ for a in moved]
    assert "PlaceOrder" in kinds
    assert kinds == sorted(kinds, key=lambda k: k != "CancelOrder")


def test_repricing_leaves_no_side_unquoted():
    r = run_scenario(preset_config("trending", seed=2, duration_s=60), {"mm": STRATEGIES["glft_tox"]})
    assert r.gate_stats["mm"].get(RejectReason.RISK_CROSS, 0) == 0


def test_toxicity_counts_each_fill_by_its_quantity():
    """A large fill followed by an adverse move must weigh more than a one-lot fill."""
    from mm.core.types import Fill

    def run(qty):
        mm = MarketMaker(MMConfig(), LIMITS)
        fill = Fill(1, S, 10_000, qty, "mm", "x", 1, 1, Side.SELL)
        mm.on_event(Filled(S, fill, Side.BUY, 0), state(now=S))
        mm.toxicity.on_mid(10 * S, 9_980.0, 1.0)
        return mm.toxicity.alpha

    assert run(8) > run(1) + 0.2
