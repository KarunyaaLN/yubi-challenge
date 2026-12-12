"""Bradley-Terry ratings on an Elo-like scale for head-to-head results.

Bradley-Terry fits P(i beats j) = p_i / (p_i + p_j) to all results at once, so, unlike
sequential Elo updates, the ratings do not depend on the order the matches were played in.
"""
from __future__ import annotations

import math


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
