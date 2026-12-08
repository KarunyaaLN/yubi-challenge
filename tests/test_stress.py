import json
import re

from mm.cli import main
from mm.runner.stress import run_stress, write_stress


def small():
    return run_stress("toxic", seeds=[1000], duration_s=10, strategies=["glft_tox", "fixed"],
                      informed=(0, 4), latency_ms=(0.5, 5))


def test_grid_shape_and_axes():
    s = small()
    assert s["informed"] == [0, 4] and s["latency_ms"] == [0.5, 5]
    for key in ("glft_tox", "fixed"):
        grid = s["cells"][key]
        assert len(grid) == 2 and all(len(row) == 2 for row in grid)
        assert all({"mean", "lo", "hi", "n"} <= set(cell) for row in grid for cell in row)
    assert len(s["edge"]) == 2 and len(s["edge"][0]) == 2  # ours minus fixed, per cell


def test_stress_is_deterministic():
    assert small() == small()


def test_more_informed_traders_hurt_the_fixed_spread_bot():
    """Sanity of the experiment itself: informed flow is costly for a naive quoter."""
    s = run_stress("toxic", seeds=[1000, 1001, 1002], duration_s=30, strategies=["fixed"],
                   informed=(0, 8), latency_ms=(1,))
    none, many = s["cells"]["fixed"][0][0]["mean"], s["cells"]["fixed"][1][0]["mean"]
    assert many < none


def test_page_is_self_contained(tmp_path):
    html = write_stress(small(), tmp_path).read_text(encoding="utf-8")
    assert not re.search(r'(src|href)="https?://', html)
    data = json.loads(re.search(r'<script id="stress-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert data["preset"] == "toxic"
    assert (tmp_path / "stress.json").exists()


def test_cli_stress(tmp_path, capsys):
    assert main(["stress", "--preset", "calm", "--seeds", "1", "--duration", "5",
                 "--informed", "0,2", "--latency-ms", "1,5", "--out", str(tmp_path)]) == 0
    assert "stress.html" in capsys.readouterr().out
