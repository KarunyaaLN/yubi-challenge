from mm.agent.baselines import STRATEGIES
from mm.live import LiveSession
from mm.playground import parse_request
from mm.runner.scenario import run_scenario


def session(**body):
    return LiveSession(parse_request({"preset": "calm", "duration_s": 10, **body}))


def drain(s):
    frames = []
    while (f := s.step()) is not None:
        frames.append(f)
    return frames


def test_frames_advance_in_fixed_steps_until_the_end():
    s = session()
    frames = drain(s)
    assert len(frames) == 100 and frames[0]["t"] == 0.1 and frames[-1]["t"] == 10.0
    assert s.done and s.step() is None


def test_live_run_matches_the_batch_run_exactly():
    s = session(rivals=True)
    drain(s)
    batch = run_scenario(s.req.cfg, {k: STRATEGIES[k] for k in ("glft_tox", "fixed", "penny")})
    assert s.summary()["fill_log_hash"] == batch.fill_log_hash[:16]


def test_every_fill_reaches_the_tape_once():
    s = session(preset="volatile")
    frames = drain(s)
    assert sum(len(f["trades"]) for f in frames) == len(s.sim.result.fills)


def test_book_is_sorted_uncrossed_and_marks_our_orders():
    for f in drain(session(preset="volatile")):
        bids, asks = [p for p, _, _ in f["bids"]], [p for p, _, _ in f["asks"]]
        assert bids == sorted(bids, reverse=True) and asks == sorted(asks)
        if bids and asks:
            assert bids[0] < asks[0]
        assert all(0 <= own <= qty for _, qty, own in f["bids"] + f["asks"])


def test_pause_stops_time_and_resume_continues():
    s = session()
    s.step()
    s.pause()
    assert s.step() is None and s.sim.now_ns == 100_000_000
    s.resume()
    assert s.step()["t"] == 0.2


def test_injected_crash_drops_the_value_and_is_logged():
    s = session(duration_s=20)
    for _ in range(50):
        s.step()
    before = s.step()["value"]
    s.inject_crash(40)
    f = s.step()
    assert f["value"] <= before - 39
    assert any("crash" in e.lower() for e in f["events"])
    later = [s.step() for _ in range(30)]
    assert min(x["mid"] for x in later if x["mid"] is not None) < before - 20  # the market follows


def test_speed_is_bounded():
    s = session()
    s.set_speed(1000)
    assert s.speed == 50
    s.set_speed(0)
    assert s.speed == 0.25



def test_tape_names_each_market_maker_by_strategy():
    s = session(preset="volatile", rivals=True)
    names = {t[side] for f in drain(s) for t in f["trades"] for side in ("taker", "maker")}
    assert "mm" not in names and {"glft_tox", "fixed", "penny"} & names
