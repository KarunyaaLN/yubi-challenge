import json
import re

from mm.agent.baselines import STRATEGIES
from mm.analytics.replay import build_replay, write_replay
from mm.risk.limits import RiskLimits
from mm.runner.scenario import preset_config, run_scenario


def replay_of(preset, seed=1, duration_s=30):
    r = run_scenario(preset_config(preset, seed=seed, duration_s=duration_s),
                     {"glft_tox": STRATEGIES["glft_tox"]})
    return r, build_replay(r, "glft_tox")


def test_series_share_one_time_grid():
    r, rep = replay_of("volatile")
    n = len(rep["t"])
    assert rep["t"][0] == 0 and rep["t"][-1] == 30.0 and n == 301
    for key in ("value", "mid", "bid", "ask", "inventory", "pnl", "alpha"):
        assert len(rep[key]) == n, key


def test_inventory_and_trades_match_the_fills():
    r, rep = replay_of("trending")
    own = [f for f in r.fills if "glft_tox" in (f.maker_id, f.taker_id)]
    assert len(rep["trades"]) == len(own)
    assert max(abs(q) for q in rep["inventory"]) <= RiskLimits().q_max
    assert rep["meta"]["final_pnl"] == round(r.ledger.pnl("glft_tox", r.fundamental.value_at(30_000_000_000)) / 100, 1)


def test_quotes_never_cross_in_the_replay():
    _, rep = replay_of("flash_crash", duration_s=60)
    assert all(b is None or a is None or b < a for b, a in zip(rep["bid"], rep["ask"]))


def test_flash_crash_replay_logs_the_jump():
    _, rep = replay_of("flash_crash", duration_s=60)
    texts = [e["text"] for e in rep["events"]]
    assert any("jump" in t.lower() for t in texts)
    times = [e["t"] for e in rep["events"]]
    assert times == sorted(times)


def test_replay_page_is_one_self_contained_file(tmp_path):
    reps = {p: replay_of(p, duration_s=10)[1] for p in ("calm", "flash_crash")}
    html = write_replay(reps, tmp_path).read_text(encoding="utf-8")
    assert not re.search(r'(src|href)="https?://', html)
    data = json.loads(re.search(r'<script id="replay-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert set(data) == {"calm", "flash_crash"}


def test_jump_entries_are_not_repeated_within_the_cooldown():
    _, rep = replay_of("flash_crash", duration_s=60)
    jumps = [e["t"] for e in rep["events"] if e["text"].startswith("Jump detected")]
    assert all(b - a >= 0.5 for a, b in zip(jumps, jumps[1:]))
