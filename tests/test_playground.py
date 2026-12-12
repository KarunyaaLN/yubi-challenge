import json
import threading
import urllib.error
import urllib.request

import pytest

from mm.analytics.replay import render_replay
from mm.playground import make_server, parse_request, run_request


def test_defaults_are_sensible():
    req = parse_request({})
    assert req.cfg.preset == "flash_crash" and req.cfg.seed == 1000
    assert req.cfg.duration_s == 60 and req.strategy == "glft_tox" and req.rivals is False


def test_overrides_are_applied():
    req = parse_request({"preset": "toxic", "seed": 7, "duration_s": 30, "latency_ms": 5,
                         "counts": {"informed": 6}, "strategy": "fixed", "rivals": True})
    assert (req.cfg.preset, req.cfg.seed, req.cfg.duration_s) == ("toxic", 7, 30)
    assert req.cfg.mm_latency_ns == 5_000_000 and req.cfg.counts["informed"] == 6
    assert req.cfg.counts["noise"] == 2  # untouched preset value
    assert req.strategy == "fixed" and req.rivals is True


@pytest.mark.parametrize("body, message", [
    ({"preset": "moon"}, "preset"),
    ({"strategy": "magic"}, "strategy"),
    ({"duration_s": 1000}, "duration_s"),
    ({"duration_s": "long"}, "duration_s"),
    ({"latency_ms": 0}, "latency_ms"),
    ({"counts": {"informed": 99}}, "informed"),
    ({"counts": {"aliens": 1}}, "aliens"),
    ({"seed": -1}, "seed"),
    ([], "object"),
])
def test_bad_requests_are_rejected_with_the_field_named(body, message):
    with pytest.raises(ValueError, match=message):
        parse_request(body)


def test_run_request_is_deterministic_and_summarised():
    req = parse_request({"preset": "calm", "duration_s": 10, "rivals": True})
    a, b = run_request(req), run_request(req)
    assert a["summary"] == b["summary"]
    assert set(a["summary"]["pnl"]) == {"glft_tox", "fixed", "penny"}
    assert 'id="replay-data"' in a["html"] and "__REPLAY_DATA__" not in a["html"]


def test_render_replay_embeds_the_data():
    html = render_replay({"calm": {"t": [0], "meta": {}}})
    assert '"calm"' in html and "__REPLAY_DATA__" not in html


@pytest.fixture()
def server():
    srv = make_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _post(url, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=60)


def test_server_serves_page_and_runs(server):
    page = urllib.request.urlopen(server + "/", timeout=10).read().decode()
    assert "<form" in page and "/api/run" in page
    out = json.loads(_post(server + "/api/run", {"preset": "calm", "duration_s": 10}).read())
    assert out["summary"]["pnl"]["glft_tox"] is not None and "<html" in out["html"]


def test_server_rejects_bad_input_and_unknown_paths(server):
    with pytest.raises(urllib.error.HTTPError) as bad:
        _post(server + "/api/run", b"{not json")
    assert bad.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as invalid:
        _post(server + "/api/run", {"preset": "moon"})
    assert invalid.value.code == 400 and "preset" in json.loads(invalid.value.read())["error"]
    with pytest.raises(urllib.error.HTTPError) as missing:
        urllib.request.urlopen(server + "/nope", timeout=10)
    assert missing.value.code == 404


def test_results_files_are_served_only_from_the_whitelist(tmp_path):
    (tmp_path / "report.html").write_text("<html>report</html>", encoding="utf-8")
    srv = make_server(port=0, out_dir=tmp_path)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert urllib.request.urlopen(base + "/out/report.html", timeout=10).read() == b"<html>report</html>"
        for path in ("/out/stress.html", "/out/../pyproject.toml", "/out/metrics.json"):
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(base + path, timeout=10)
            assert err.value.code == 404
        status = json.loads(urllib.request.urlopen(base + "/api/results", timeout=10).read())
        assert status == {"report.html": True, "replay.html": False, "stress.html": False, "arena.html": False}
    finally:
        srv.shutdown()
        srv.server_close()


def test_bind_message_warns_when_not_local():
    from mm.playground import bind_message

    assert bind_message("127.0.0.1", 8000) == "dashboard: http://127.0.0.1:8000  (Ctrl+C to stop)"
    msg = bind_message("0.0.0.0", 8000)
    assert "http://127.0.0.1:8000" in msg and "warning" in msg.lower()
