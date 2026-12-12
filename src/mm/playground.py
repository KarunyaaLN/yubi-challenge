"""Local playground: pick a market, run it, watch the replay. Standard library only.

`mm serve` starts it on http://127.0.0.1:8000. It binds to localhost only and bounds every input
(run length, trader counts, latency), so one request cannot tie the machine up for long.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mm.agent.baselines import STRATEGIES
from mm.analytics.metrics import compute_metrics
from mm.analytics.replay import build_replay, render_replay
from mm.market.fundamental import PRESETS
from mm.runner.scenario import KINDS, ScenarioConfig, preset_config, run_scenario

PAGE = Path(__file__).parent / "analytics" / "playground.html"
BUILT_IN = ("glft_tox", "glft_plain", "fixed", "penny")
RIVALS = ("fixed", "penny")
MAX_BODY = 10_000


@dataclass(frozen=True)
class PlaygroundRequest:
    cfg: ScenarioConfig
    strategy: str
    rivals: bool


def _number(body: dict, key: str, default: float, lo: float, hi: float, integer: bool = False):
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be a number")
    if integer and value != int(value):
        raise ValueError(f"{key} must be a whole number")
    if not lo <= value <= hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return int(value) if integer else float(value)


def parse_request(body: object) -> PlaygroundRequest:
    """Validate a run request; raises ValueError naming the offending field."""
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    preset = body.get("preset", "flash_crash")
    if preset not in PRESETS:
        raise ValueError(f"preset must be one of {', '.join(PRESETS)}")
    strategy = body.get("strategy", "glft_tox")
    if strategy not in BUILT_IN:
        raise ValueError(f"strategy must be one of {', '.join(BUILT_IN)}")
    seed = _number(body, "seed", 1000, 0, 10**9, integer=True)
    duration = _number(body, "duration_s", 60, 5, 120)
    latency_ms = _number(body, "latency_ms", 1.0, 0.01, 50)
    cfg = preset_config(preset, seed=seed, duration_s=duration)
    counts = dict(cfg.counts)
    raw_counts = body.get("counts", {})
    if not isinstance(raw_counts, dict):
        raise ValueError("counts must be an object")
    for kind, value in raw_counts.items():
        if kind not in KINDS:
            raise ValueError(f"unknown trader kind {kind!r}; use {', '.join(KINDS)}")
        counts[kind] = _number(raw_counts, kind, 0, 0, 20, integer=True)
    rivals = bool(body.get("rivals", False))
    cfg = replace(cfg, counts=counts, mm_latency_ns=int(latency_ms * 1e6))
    return PlaygroundRequest(cfg, strategy, rivals)


def run_request(req: PlaygroundRequest) -> dict:
    """Run the scenario; return a summary per strategy and the replay page for the chosen one."""
    keys = [req.strategy] + ([k for k in RIVALS if k != req.strategy] if req.rivals else [])
    result = run_scenario(req.cfg, {k: STRATEGIES[k] for k in keys})
    metrics = {k: compute_metrics(result, k) for k in keys}
    summary = {
        "pnl": {k: round(m.pnl_ticks, 1) for k, m in metrics.items()},
        "max_drawdown": {k: round(m.max_drawdown_ticks, 1) for k, m in metrics.items()},
        "peak_inventory": {k: m.inv_max_abs for k, m in metrics.items()},
        "lots_filled": {k: m.lots for k, m in metrics.items()},
        "informed_share": {k: round(m.informed_share_true, 3) for k, m in metrics.items()},
        "regime": {"sigma": round(result.regime.sigma, 2), "jump_rate": round(result.regime.jump_rate, 3),
                   "drift": round(result.regime.drift, 2)},
        "fill_log_hash": result.fill_log_hash[:16],
    }
    html = render_replay({req.cfg.preset: build_replay(result, req.strategy)})
    return {"summary": summary, "html": html}


class _Handler(BaseHTTPRequestHandler):
    server_version = "mm-playground"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode(), "application/json")

    def do_GET(self):  # noqa: N802 (http.server naming)
        url = urlsplit(self.path)
        if url.path in ("/", "/index.html"):
            page = PAGE.read_text(encoding="utf-8").replace(
                "__OPTIONS__", json.dumps({"presets": list(PRESETS), "strategies": list(BUILT_IN),
                                           "kinds": list(KINDS)}))
            self._send(200, page.encode(), "text/html; charset=utf-8")
        elif url.path == "/api/live":
            self._stream(parse_qs(url.query))
        elif url.path == "/api/results":
            out_dir = self.server.out_dir
            self._json(200, {name: (out_dir / name).is_file() for name in RESULT_FILES})
        elif url.path.startswith("/out/") and url.path[5:] in RESULT_FILES:
            path = self.server.out_dir / url.path[5:]
            if path.is_file():
                self._send(200, path.read_bytes(), "text/html; charset=utf-8")
            else:
                self._json(404, {"error": f"{path.name} not generated yet"})
        else:
            self._json(404, {"error": "not found"})

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._json(413, {"error": "request too large"})
            return None
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "body is not valid JSON"})
            return None

    def do_POST(self):  # noqa: N802
        if self.path not in ("/api/run", "/api/live/control"):
            self._json(404, {"error": "not found"})
            return
        body = self._read_json()
        if body is None:
            return
        if self.path == "/api/live/control":
            self._control(body)
            return
        try:
            req = parse_request(body)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, run_request(req))

    # -- live sessions -------------------------------------------------------------------
    def _stream(self, query: dict) -> None:
        from mm.live import STEP_NS, LiveSession

        body = query_to_body(query)
        try:
            speed = _number(body, "speed", 1.0, 0.25, 50)
            session = LiveSession(parse_request(body))
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        session.set_speed(speed)
        with SESSIONS_LOCK:
            SESSIONS[session.id] = session
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        step_s = STEP_NS / 1e9
        started = time.monotonic()
        try:
            self._event("hello", {"id": session.id, "duration": session.req.cfg.duration_s,
                                  "strategy": session.pid, "keys": session.keys})
            while not session.done and time.monotonic() - started < MAX_SESSION_S:
                tick = time.monotonic()
                frame = session.step()
                if frame is None:  # paused
                    time.sleep(0.05)
                    continue
                self._event("frame", frame)
                time.sleep(max(0.0, step_s / session.speed - (time.monotonic() - tick)))
            if session.done:
                self._event("done", session.summary())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # the browser went away
        finally:
            with SESSIONS_LOCK:
                SESSIONS.pop(session.id, None)

    def _event(self, name: str, payload: dict) -> None:
        message = f"event: {name}\ndata: {json.dumps(payload)}\n\n"
        self.wfile.write(message.encode())
        self.wfile.flush()

    def _control(self, body: dict) -> None:
        if not isinstance(body, dict) or "id" not in body or "action" not in body:
            self._json(400, {"error": "control needs id and action"})
            return
        with SESSIONS_LOCK:
            session = SESSIONS.get(body["id"])
        if session is None:
            self._json(404, {"error": "no such live session"})
            return
        action = body["action"]
        try:
            if action == "pause":
                session.pause()
            elif action == "resume":
                session.resume()
            elif action == "speed":
                session.set_speed(_number(body, "value", 1.0, 0.25, 50))
            elif action == "crash":
                session.inject_crash(_number(body, "value", 40.0, 5, 200))
            else:
                raise ValueError("action must be pause, resume, speed or crash")
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"ok": True, "paused": session.paused, "speed": session.speed})


SESSIONS: dict = {}
SESSIONS_LOCK = threading.Lock()
MAX_SESSION_S = 15 * 60


def query_to_body(query: dict) -> dict:
    """Turn ?preset=calm&informed=8&rivals=1 into a parse_request body (numbers parsed)."""
    def value(text: str):
        try:
            return int(text)
        except ValueError:
            try:
                return float(text)
            except ValueError:
                return text

    body: dict = {}
    counts: dict = {}
    for key, values in query.items():
        raw = values[-1]
        if key in KINDS:
            counts[key] = value(raw)
        elif key == "rivals":
            body[key] = raw.lower() in ("1", "true", "yes", "on")
        else:
            body[key] = value(raw)
    if counts:
        body["counts"] = counts
    return body


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def bind_message(host: str, port: int) -> str:
    """What `mm serve` prints: the URL, plus a warning when listening beyond this machine."""
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    msg = f"dashboard: http://{shown}:{port}  (Ctrl+C to stop)"
    if host not in LOCAL_HOSTS:
        msg += (f"\nwarning: listening on {host}, so other machines on the network can reach it;"
                " it has no login. Use this only inside a container or a trusted network.")
    return msg


RESULT_FILES = ("report.html", "replay.html", "stress.html", "arena.html")  # the only files served from out/


def make_server(host: str = "127.0.0.1", port: int = 8000, out_dir: Path = Path("out")) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), _Handler)
    server.daemon_threads = True
    server.out_dir = Path(out_dir)
    return server
