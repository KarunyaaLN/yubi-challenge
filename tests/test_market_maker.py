from mm.agent.baselines import STRATEGIES
from mm.agent.interface import MarketState, SimAdapter
from mm.agent.market_maker import MarketMaker, MMConfig
from mm.accounting.ledger import Ledger
from mm.core.types import PlaceOrder, Side, Timer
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
