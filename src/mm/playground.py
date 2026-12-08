"""Local playground: pick a market, run it, watch the replay. Standard library only.

`mm serve` starts it on http://127.0.0.1:8000. It binds to localhost only and bounds every input
(run length, trader counts, latency), so one request cannot tie the machine up for long.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
        if self.path in ("/", "/index.html"):
            page = PAGE.read_text(encoding="utf-8").replace(
                "__OPTIONS__", json.dumps({"presets": list(PRESETS), "strategies": list(BUILT_IN),
                                           "kinds": list(KINDS)}))
            self._send(200, page.encode(), "text/html; charset=utf-8")
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path != "/api/run":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._json(413, {"error": "request too large"})
            return
        try:
            req = parse_request(json.loads(self.rfile.read(length) or b"{}"))
        except json.JSONDecodeError:
            self._json(400, {"error": "body is not valid JSON"})
            return
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, run_request(req))


def make_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), _Handler)
