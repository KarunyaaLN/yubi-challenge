"""Replay page: one self-contained HTML file to watch the agent trade, scenario by scenario."""
from __future__ import annotations

import json
from bisect import bisect_right
from pathlib import Path

from mm.agent.market_maker import MMConfig
from mm.analytics.metrics import MidSeries, own_fills
from mm.core.types import SUBTICKS_PER_TICK
from mm.runner.scenario import RunResult

TEMPLATE = Path(__file__).with_name("replay_template.html")
INFORMED = ("informed", "sniper")


def _r(x: float | None, nd: int = 2) -> float | None:
    return None if x is None else round(x, nd)


def build_replay(result: RunResult, pid: str, step_ns: int = 100_000_000) -> dict:
    """Sample everything the page draws onto one time grid (default 0.1 s)."""
    duration_ns = int(result.cfg.duration_s * 1e9)
    grid = list(range(0, duration_ns + 1, step_ns))
    mids = MidSeries(result.mids, result.fundamental.value_at(0))
    quotes = result.quotes.get(pid, [])
    quote_ts = [t for t, _, _ in quotes]
    alphas = result.alpha.get(pid, [])
    fees = result.cfg.fees

    fills = list(own_fills(result, pid))
    bid, ask, alpha, inventory, pnl = [], [], [], [], []
    position, cash, i = 0, 0.0, 0
    for t in grid:
        while i < len(fills) and fills[i][0].ts_ns <= t:
            f, side, _ = fills[i]
            fee = fees.taker_subticks if f.taker_id == pid else fees.maker_subticks
            cash -= side * f.price * f.qty + fee * f.qty / SUBTICKS_PER_TICK
            position += side * f.qty
            i += 1
        k = bisect_right(quote_ts, t) - 1
        bid.append(quotes[k][1] if k >= 0 else None)
        ask.append(quotes[k][2] if k >= 0 else None)
        alpha.append(_r(alphas[k], 3) if 0 <= k < len(alphas) else None)
        inventory.append(position)
        pnl.append(_r(cash + position * mids.at(t), 1))

    trades = [
        {"t": _r(f.ts_ns / 1e9, 3), "price": f.price, "side": side, "qty": f.qty,
         "informed": result.kinds.get(other) in INFORMED, "who": result.kinds.get(other, "?")}
        for f, side, other in fills
    ]

    events, last = [], {}
    for t, text in result.journal.get(pid, []):
        if t - last.get(text, -10**18) >= 500_000_000:  # one entry per cooldown window
            events.append({"t": _r(t / 1e9, 3), "text": text})
            last[text] = t
    threshold = MMConfig().withdraw_alpha
    above = False
    for t, a in zip(quote_ts, alphas):
        if (a > threshold) != above:
            above = a > threshold
            events.append({"t": _r(t / 1e9, 3), "text": (
                f"Toxicity {a:.2f} above {threshold}: quoting only the side that reduces inventory"
                if above else f"Toxicity back to {a:.2f}: quoting both sides")})
    if result.killed_ns.get(pid) is not None:
        events.append({"t": _r(result.killed_ns[pid] / 1e9, 3),
                       "text": "Drawdown limit hit: kill switch, flatten only"})
    for t in result.fundamental.jump_times_ns:
        if t <= duration_ns:
            events.append({"t": _r(t / 1e9, 3), "text": "Market: true value jumps (sniper fires)"})
    events.sort(key=lambda e: e["t"])

    regime = result.regime
    return {
        "t": [_r(t / 1e9, 3) for t in grid],
        "value": [_r(result.fundamental.value_at(t)) for t in grid],
        "mid": [_r(mids.at(t)) for t in grid],
        "bid": bid, "ask": ask, "alpha": alpha, "inventory": inventory, "pnl": pnl,
        "trades": trades, "events": events,
        "meta": {
            "preset": result.cfg.preset, "seed": result.cfg.seed,
            "duration_s": result.cfg.duration_s, "q_max": result.cfg.risk.q_max,
            "withdraw_alpha": threshold,
            "final_pnl": _r(result.ledger.pnl(pid, result.fundamental.value_at(duration_ns))
                            / SUBTICKS_PER_TICK, 1),
            "regime": {"sigma": _r(regime.sigma), "jump_rate": _r(regime.jump_rate, 3),
                       "drift": _r(regime.drift)},
        },
    }


def render_replay(replays: dict[str, dict]) -> str:
    """The replay page as one HTML string, data embedded."""
    data = json.dumps(replays, separators=(",", ":")).replace("</", r"<\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("__REPLAY_DATA__", data)


def write_replay(replays: dict[str, dict], out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "replay.html"
    path.write_text(render_replay(replays), encoding="utf-8")
    return path
