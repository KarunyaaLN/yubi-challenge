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


# -- streaming endpoint --------------------------------------------------------------
import http.client  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402

import pytest  # noqa: E402

from mm.playground import make_server  # noqa: E402


@pytest.fixture()
def server():
    srv = make_server(port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def read_events(port, query, on_hello=None, limit=1000):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("GET", "/api/live?" + query)
    resp = conn.getresponse()
    assert resp.status == 200 and resp.getheader("Content-Type").startswith("text/event-stream")
    events, name = [], None
    while len(events) < limit:
        line = resp.readline().decode()
        if not line:
            break
        line = line.rstrip("\n")
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            payload = json.loads(line[6:])
            events.append((name, payload))
            if name == "hello" and on_hello:
                on_hello(payload)
            if name == "done":
                break
    conn.close()
    return events


def control(port, body):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/api/live/control", json.dumps(body), {"Content-Type": "application/json"})
    resp = conn.getresponse()
    return resp.status, json.loads(resp.read() or b"{}")


def test_stream_sends_hello_frames_and_done(server):
    events = read_events(server, "preset=calm&duration_s=5&speed=50")
    names = [n for n, _ in events]
    assert names[0] == "hello" and names[-1] == "done" and names.count("frame") == 50
    assert events[-1][1]["pnl"]["glft_tox"] is not None


def test_stream_rejects_bad_parameters(server):
    conn = http.client.HTTPConnection("127.0.0.1", server, timeout=10)
    conn.request("GET", "/api/live?preset=moon")
    resp = conn.getresponse()
    assert resp.status == 400 and "preset" in json.loads(resp.read())["error"]


def test_controls_reach_a_running_session(server):
    statuses = []

    def on_hello(hello):
        sid = hello["id"]
        statuses.append(control(server, {"id": sid, "action": "speed", "value": 50})[0])
        statuses.append(control(server, {"id": sid, "action": "crash", "value": 30})[0])

    events = read_events(server, "preset=calm&duration_s=5&speed=10", on_hello=on_hello)
    assert statuses == [200, 200]
    assert any("crash" in e.lower() for n, p in events if n == "frame" for e in p["events"])


def test_control_errors(server):
    assert control(server, {"id": "nope", "action": "pause"})[0] == 404
    assert control(server, {"action": "pause"})[0] == 400


def test_tape_names_each_market_maker_by_strategy():
    s = session(preset="volatile", rivals=True)
    names = {t[side] for f in drain(s) for t in f["trades"] for side in ("taker", "maker")}
    assert "mm" not in names and {"glft_tox", "fixed", "penny"} & names
