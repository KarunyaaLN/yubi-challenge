import json
import math
import re
from pathlib import Path

import pytest

from mm.runner.arena import bradley_terry, run_arena, write_arena

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "example_bot.py"


def test_bradley_terry_matches_the_closed_form_for_two_players():
    # 9 wins of 10 for A; with half a pseudo-win and half a pseudo-loss each, A:B = 9.5:1.5
    r = bradley_terry(["A", "B"], {("A", "B"): (9, 0, 1)})
    assert math.isclose(r["A"] - r["B"], 400 * math.log10(9.5 / 1.5), rel_tol=1e-6)
    assert math.isclose((r["A"] + r["B"]) / 2, 1500, rel_tol=1e-9)


def test_bradley_terry_is_symmetric_and_transitive():
    even = bradley_terry(["A", "B"], {("A", "B"): (5, 0, 5)})
    assert math.isclose(even["A"], even["B"])
    chain = bradley_terry(["A", "B", "C"], {("A", "B"): (8, 0, 2), ("B", "C"): (8, 0, 2), ("A", "C"): (10, 0, 0)})
    assert chain["A"] > chain["B"] > chain["C"]
    draws = bradley_terry(["A", "B"], {("A", "B"): (0, 6, 0)})
    assert math.isclose(draws["A"], draws["B"])


def small(keys=("glft_tox", "fixed", "penny")):
    return run_arena(["calm", "toxic"], [1000], 10, list(keys))


def test_arena_plays_every_pair_in_every_regime_and_seed():
    a = small()
    assert a["games"] == 3 * 2 * 1  # pairs x regimes x seeds
    for k, rec in a["record"].items():
        assert rec["w"] + rec["d"] + rec["l"] == 4  # two opponents x two regimes
    for x in a["players"]:
        for y in a["players"]:
            if x != y:
                assert math.isclose(a["h2h"][x][y]["score"] + a["h2h"][y][x]["score"], 1.0)
                assert a["h2h"][x][y]["margin"] == -a["h2h"][y][x]["margin"]
    assert sorted(a["leaderboard"], key=lambda k: -a["ratings"][k]) == a["leaderboard"]


def test_arena_is_deterministic():
    assert small(("glft_tox", "fixed")) == small(("glft_tox", "fixed"))


def test_arena_needs_two_players():
    with pytest.raises(ValueError, match="two"):
        run_arena(["calm"], [1000], 10, ["glft_tox"])


def test_arena_page_is_self_contained(tmp_path):
    html = write_arena(small(("glft_tox", "fixed")), tmp_path).read_text(encoding="utf-8")
    assert not re.search(r'(src|href)="https?://', html)
    data = json.loads(re.search(r'<script id="arena-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert set(data["players"]) == {"glft_tox", "fixed"} and (tmp_path / "arena.json").exists()


def test_cli_arena_with_an_outside_bot(tmp_path, capsys):
    from mm.agent.baselines import STRATEGIES
    from mm.cli import main

    try:
        assert main(["arena", "--seeds", "1", "--duration", "5", "--presets", "calm",
                     "--add", f"{EXAMPLE}:ExampleBot", "--out", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "ExampleBot" in out and "arena.html" in out
    finally:
        STRATEGIES.pop("ExampleBot", None)
