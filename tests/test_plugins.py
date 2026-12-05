from pathlib import Path

import pytest

from mm.agent.baselines import STRATEGIES
from mm.agent.plugins import load_strategy
from mm.cli import main
from mm.runner.benchmark import leaderboard, run_tournament

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "example_bot.py"


def test_example_bot_loads_and_competes():
    key = load_strategy(f"{EXAMPLE}:ExampleBot")
    try:
        assert key == "ExampleBot" and key in STRATEGIES
        tour = run_tournament(["calm"], [1], 20, ["glft_tox", key])
        assert {r["strategy"] for r in leaderboard(tour)} == {"glft_tox", key}
        assert all(m.inv_max_abs <= 50 for m in tour.scores[key])  # outside bots pass the risk gate too
    finally:
        STRATEGIES.pop("ExampleBot", None)


def test_bad_specs_fail_with_a_clear_message(tmp_path):
    with pytest.raises(ValueError, match="path/to/file.py:ClassName"):
        load_strategy("no_colon_here")
    with pytest.raises(ValueError, match="not found"):
        load_strategy(f"{tmp_path / 'missing.py'}:X")
    bad = tmp_path / "bad.py"
    bad.write_text("class NotAStrategy:\n    pass\n")
    with pytest.raises(ValueError, match="on_timer"):
        load_strategy(f"{bad}:NotAStrategy")


def test_cli_tournament_accepts_an_added_bot(capsys):
    try:
        assert main(["tournament", "--seeds", "1", "--duration", "10", "--add", f"{EXAMPLE}:ExampleBot"]) == 0
        assert "ExampleBot" in capsys.readouterr().out
    finally:
        STRATEGIES.pop("ExampleBot", None)
