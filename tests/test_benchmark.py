import json
import time

from mm.analytics.report import write_report
from mm.cli import main
from mm.runner.benchmark import leaderboard, run_sweep, run_tournament

KEYS = ["glft_tox", "fixed"]


def test_sweep_tournament_and_report(tmp_path):
    sweep = run_sweep(["calm", "toxic"], [0, 1], 20, KEYS)
    assert all(len(sweep.table[k][p]) == 2 for k in KEYS for p in ("calm", "toxic"))
    tour = run_tournament(["calm", "toxic"], [0, 1], 20, KEYS)
    board = leaderboard(tour)
    assert [r["strategy"] for r in board] == sorted(
        KEYS, key=lambda k: -next(r["mean_pnl"] for r in board if r["strategy"] == k)
    )
    html = write_report(sweep, tour, {"events_per_s": 1.0}, tmp_path).read_text(encoding="utf-8")
    assert 'src="http' not in html and "<link" not in html and "<script src" not in html
    assert '<img src="data:image/png;base64,' in html
    data = json.loads((tmp_path / "metrics.json").read_text())
    assert data["tournament"] and data["sweep"]["glft_tox"]["toxic"]["pnl_ticks"]["mean"] is not None


def test_cli_all_respects_budget(tmp_path, capsys):
    started = time.perf_counter()
    assert main(["all", "--budget-s", "8", "--out", str(tmp_path)]) == 0
    assert time.perf_counter() - started < 16
    out = capsys.readouterr().out
    assert "report.html" in out and "glft_tox" in out


def test_cli_run_single_scenario(capsys):
    assert main(["run", "--scenario", "configs/calm.toml", "--strategy", "fixed",
                 "--duration", "10"]) == 0
    assert "pnl_ticks" in capsys.readouterr().out


def test_budget_counts_time_already_spent(monkeypatch):
    """The container passes its start time, so time spent in tests reduces the benchmark."""
    from mm.cli import remaining_budget
    monkeypatch.setenv("MM_START_EPOCH", str(time.time() - 100))
    assert 45 <= remaining_budget(150) <= 50
    monkeypatch.setenv("MM_START_EPOCH", str(time.time() - 1000))
    assert remaining_budget(150) == 10  # floor: still produce a small report
    monkeypatch.delenv("MM_START_EPOCH")
    assert remaining_budget(150) == 150
