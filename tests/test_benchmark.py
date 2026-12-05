import json
import re
import time

from mm.analytics.report import write_report
from mm.cli import main
from mm.runner.benchmark import leaderboard, run_ablation, run_sweep, run_tournament

KEYS = ["glft_tox", "fixed"]


def test_sweep_tournament_and_report(tmp_path):
    sweep = run_sweep(["calm", "toxic"], [0, 1], 20, KEYS)
    assert all(len(sweep.table[k][p]) == 2 for k in KEYS for p in ("calm", "toxic"))
    tour = run_tournament(["calm", "toxic"], [0, 1], 20, KEYS)
    board = leaderboard(tour)
    assert [r["strategy"] for r in board] == sorted(
        KEYS, key=lambda k: -next(r["mean_pnl"] for r in board if r["strategy"] == k)
    )
    abl = run_ablation(["calm"], [0, 1], 10, "glft_tox", "glft_plain", rivals=("fixed",))
    html = write_report(sweep, tour, {"events_per_s": 1.0}, tmp_path, abl).read_text(encoding="utf-8")
    assert "Ablation" in html
    assert 'src="http' not in html and "<link" not in html and "<script src" not in html
    charts = json.loads(re.search(
        r'<script id="report-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert set(charts) >= {"pnl", "inventory", "markout", "calibration", "presets", "labels"}
    assert len(charts["pnl"]["glft_tox"]) == 2  # one cell per regime
    assert 'href="replay.html"' in html
    assert "matplotlib" not in html
    data = json.loads((tmp_path / "metrics.json").read_text())
    assert data["ablation"]["vs_rivals"]["n"] == 2
    assert data["tournament"] and data["sweep"]["glft_tox"]["toxic"]["pnl_ticks"]["mean"] is not None


def test_cli_all_respects_budget(tmp_path, capsys):
    started = time.perf_counter()
    assert main(["all", "--budget-s", "8", "--out", str(tmp_path)]) == 0
    assert time.perf_counter() - started < 16
    out = capsys.readouterr().out
    assert "report.html" in out and "glft_tox" in out
    assert (tmp_path / "replay.html").stat().st_size > 10_000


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


def test_paired_summary_known_values():
    from mm.runner.benchmark import paired_summary
    a = [10.0, 20.0, -100.0, 40.0]
    b = [0.0, 25.0, -300.0, 30.0]
    s = paired_summary(a, b)
    assert s["mean_diff"] == (10 - 5 + 200 + 10) / 4
    assert s["win_rate"] == 0.75
    assert s["worst5_a"] == -100.0 and s["worst5_b"] == -300.0  # n < 20: worst single run
    assert s["ci_low"] < s["mean_diff"] < s["ci_high"]


def test_ablation_pairs_identical_seeds():
    from mm.runner.benchmark import run_ablation
    abl = run_ablation(["calm"], [0, 1], 10, "glft_tox", "glft_plain", rivals=("fixed",))
    assert set(abl) == {"solo", "vs_rivals"}
    for rows in abl.values():
        assert [(p, s) for p, s, _, _ in rows] == [("calm", 0), ("calm", 1)]
