"""Round-robin arena: every strategy meets every other one head-to-head in one order book,
in every regime and seed, and the results become Bradley-Terry ratings on an Elo-like scale.

Bradley-Terry fits P(i beats j) = p_i / (p_i + p_j) to all results at once, so, unlike
sequential Elo updates, the ratings do not depend on the order the matches were played in.
"""
from __future__ import annotations

import json
import math
from itertools import combinations
from pathlib import Path

from mm.agent.baselines import STRATEGIES
from mm.runner.scenario import preset_config, run_scenario

DRAW_TICKS = 1.0  # final PnLs closer than this count as a draw
TEMPLATE = Path(__file__).resolve().parent.parent / "analytics" / "arena_template.html"


def bradley_terry(players: list[str], results: dict[tuple[str, str], tuple[int, int, int]]) -> dict[str, float]:
    """Ratings from {(a, b): (wins_a, draws, wins_b)}; 1500 = geometric-mean player, +400 = 10:1 odds.

    Each pair that met gets one virtual draw (half a win each) so an unbeaten player still has a
    finite rating. Fitted with Hunter's minorise-maximise iteration.
    """
    wins = dict.fromkeys(players, 0.0)
    games: dict[tuple[str, str], float] = {}
    for (a, b), (wa, d, wb) in results.items():
        wins[a] += wa + d / 2 + 0.5
        wins[b] += wb + d / 2 + 0.5
        games[(a, b)] = games.get((a, b), 0.0) + wa + d + wb + 1
    strength = dict.fromkeys(players, 1.0)
    for _ in range(10_000):
        new = {}
        for i in players:
            denom = sum(n / (strength[a] + strength[b]) for (a, b), n in games.items() if i in (a, b))
            new[i] = wins[i] / denom if denom else strength[i]
        scale = math.exp(sum(math.log(v) for v in new.values()) / len(new))
        new = {k: v / scale for k, v in new.items()}
        done = max(abs(new[k] - strength[k]) for k in players) < 1e-12
        strength = new
        if done:
            break
    return {k: 1500 + 400 * math.log10(v) for k, v in strength.items()}


def run_arena(presets: list[str], seeds: list[int], duration_s: float, keys: list[str]) -> dict:
    """Every pair of strategies trades together in each (regime, seed); higher final PnL wins."""
    if len(keys) < 2:
        raise ValueError("the arena needs at least two strategies")
    final_ns = int(duration_s * 1e9)
    results: dict[tuple[str, str], list[int]] = {}
    margins: dict[tuple[str, str], list[float]] = {}
    for a, b in combinations(keys, 2):
        tally, diffs = [0, 0, 0], []
        for preset in presets:
            for seed in seeds:
                result = run_scenario(preset_config(preset, seed=seed, duration_s=duration_s),
                                      {a: STRATEGIES[a], b: STRATEGIES[b]})
                value = result.fundamental.value_at(final_ns)
                diff = (result.ledger.pnl(a, value) - result.ledger.pnl(b, value)) / 100
                diffs.append(diff)
                tally[0 if diff >= DRAW_TICKS else 2 if diff <= -DRAW_TICKS else 1] += 1
        results[(a, b)], margins[(a, b)] = tally, diffs

    ratings = bradley_terry(keys, {pair: tuple(t) for pair, t in results.items()})
    record = {k: {"w": 0, "d": 0, "l": 0} for k in keys}
    h2h: dict[str, dict] = {k: {} for k in keys}
    for (a, b), (wa, d, wb) in results.items():
        n = wa + d + wb
        margin = round(sum(margins[(a, b)]) / n, 1)
        record[a]["w"] += wa; record[a]["d"] += d; record[a]["l"] += wb  # noqa: E702
        record[b]["w"] += wb; record[b]["d"] += d; record[b]["l"] += wa  # noqa: E702
        h2h[a][b] = {"score": (wa + d / 2) / n, "games": n, "margin": margin}
        h2h[b][a] = {"score": (wb + d / 2) / n, "games": n, "margin": -margin}
    return {
        "presets": list(presets), "seeds": list(seeds), "duration_s": duration_s,
        "players": list(keys), "games": sum(sum(t) for t in results.values()),
        "ratings": {k: round(v, 1) for k, v in ratings.items()},
        "leaderboard": sorted(keys, key=lambda k: -ratings[k]),
        "record": record, "h2h": h2h,
    }


def write_arena(arena: dict, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "arena.json").write_text(json.dumps(arena, indent=2), encoding="utf-8")
    data = json.dumps(arena, separators=(",", ":")).replace("</", r"<\/")
    path = out_dir / "arena.html"
    path.write_text(TEMPLATE.read_text(encoding="utf-8").replace("__ARENA_DATA__", data), encoding="utf-8")
    return path
