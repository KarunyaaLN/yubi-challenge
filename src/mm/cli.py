"""Command line: run one scenario, benchmark, tournament, or everything within a budget."""
from __future__ import annotations

import argparse
import json
import os
import platform
import time
from dataclasses import asdict, replace
from pathlib import Path

from mm.agent.baselines import STRATEGIES
from mm.agent.plugins import load_strategy
from mm.analytics.metrics import compute_metrics, latency_percentiles
from mm.analytics.replay import build_replay, write_replay
from mm.analytics.report import write_report
from mm.market.fundamental import PRESETS
from mm.runner.benchmark import leaderboard, run_ablation, run_sweep, run_tournament
from mm.runner.scenario import load_scenario, preset_config, run_scenario

KEYS = list(STRATEGIES)
FIRST_SEED = 1000  # benchmark seeds are disjoint from every seed used while developing


def _print_board(tour) -> None:
    print(f"{'strategy':12}{'mean PnL':>10}{'95% CI':>20}{'Sharpe/h':>10}")
    for r in leaderboard(tour):
        interval = f"{r['ci_low']:.0f}..{r['ci_high']:.0f}"
        print(f"{r['strategy']:12}{r['mean_pnl']:>10.0f}{interval:>20}{r['mean_sharpe']:>10.1f}")


def _full(seeds: int, duration: float, out: Path) -> None:
    seed_list = list(range(FIRST_SEED, FIRST_SEED + seeds))
    presets = list(PRESETS)
    started = time.perf_counter()
    sweep = run_sweep(presets, seed_list, duration, KEYS)
    sweep_s = time.perf_counter() - started
    tour = run_tournament(presets, seed_list, duration, KEYS)
    ablation = run_ablation(presets, seed_list, duration, "glft_tox", "glft_plain")
    perf = {
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}",
        "events_per_s": round(sweep.events / sweep_s),
        **{k: round(v, 1) for k, v in latency_percentiles(sweep.decision_ns).items()},
    }
    path = write_report(sweep, tour, perf, out, ablation)
    replay = write_replay({
        p: build_replay(run_scenario(preset_config(p, seed=FIRST_SEED, duration_s=duration),
                                     {"glft_tox": STRATEGIES["glft_tox"]}), "glft_tox")
        for p in presets
    }, out)
    print(f"\nTournament ({seeds} seeds x {len(presets)} regimes, {duration:.0f}s each):")
    _print_board(tour)
    for mode, s in json.loads((Path(out) / "metrics.json").read_text())["ablation"].items():
        print(f"ablation {mode}: ours - no toxicity = {s['mean_diff']:+.0f} "
              f"({s['ci_low']:+.0f}..{s['ci_high']:+.0f}), "
              f"worst-5% {s['worst5_a']:.0f} vs {s['worst5_b']:.0f}")
    print(f"\nperformance: {perf}\nreport: {path}\nreplay: {replay}")


def remaining_budget(budget_s: float, floor_s: float = 10.0) -> float:
    """Budget left once time already spent since MM_START_EPOCH (set by the container) is
    subtracted, so the whole one-command run stays inside its limit."""
    started = os.environ.get("MM_START_EPOCH")
    if not started:
        return budget_s
    return max(budget_s - (time.time() - float(started)), floor_s)


def _fit_budget(budget_s: float, duration: float) -> tuple[int, float]:
    """Time a short calibration pass and size the sweep to the wall-clock budget."""
    started = time.perf_counter()
    run_sweep(list(PRESETS), [0], 2, KEYS)
    run_tournament(list(PRESETS), [0], 2, KEYS)
    run_ablation(list(PRESETS), [0], 2, "glft_tox", "glft_plain")
    per_sim_second = (time.perf_counter() - started) / 2
    # 0.6: short calibration runs underestimate per-second cost of long runs (measured)
    available = max(budget_s - (time.perf_counter() - started), 1.0) * 0.6
    seeds = int(available / (per_sim_second * duration))
    if seeds >= 3:
        return min(seeds, 30), duration
    return 3, max(2.0, available / (3 * per_sim_second))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mm", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run", help="one scenario, one strategy")
    one.add_argument("--scenario", type=Path, required=True)
    one.add_argument("--strategy", default="glft_tox",
                     help=f"one of {', '.join(KEYS)}, or the class name of an --add bot")
    one.add_argument("--duration", type=float)
    one.add_argument("--seed", type=int)
    bench = sub.add_parser("bench", help="full sweep and tournament with a fixed size")
    bench.add_argument("--seeds", type=int, default=20)
    bench.add_argument("--duration", type=float, default=120.0)
    everything = sub.add_parser("all", help="sweep and tournament sized to a time budget")
    everything.add_argument("--budget-s", type=float, default=120.0)
    everything.add_argument("--duration", type=float, default=60.0)
    tour = sub.add_parser("tournament", help="all strategies in one book")
    tour.add_argument("--seeds", type=int, default=10)
    tour.add_argument("--duration", type=float, default=60.0)
    stress = sub.add_parser("stress", help="heatmaps of PnL over informed traders x our latency")
    stress.add_argument("--preset", default="toxic")
    stress.add_argument("--seeds", type=int, default=5)
    stress.add_argument("--duration", type=float, default=60.0)
    stress.add_argument("--informed", default="0,1,2,4,8", help="comma-separated informed-trader counts")
    stress.add_argument("--latency-ms", default="0.1,0.5,1,2,5,10", help="comma-separated latencies (ms)")
    stress.add_argument("--out", type=Path, default=Path("out"))
    arena = sub.add_parser("arena", help="round-robin head-to-head ratings of all strategies")
    arena.add_argument("--seeds", type=int, default=3)
    arena.add_argument("--duration", type=float, default=60.0)
    arena.add_argument("--presets", default=",".join(PRESETS), help="comma-separated regimes")
    arena.add_argument("--out", type=Path, default=Path("out"))
    serve = sub.add_parser("serve", help="local playground web app (http://127.0.0.1:8000)")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--host", default="127.0.0.1",
                       help="interface to listen on; 0.0.0.0 is needed inside Docker (prints a warning)")
    serve.add_argument("--out", type=Path, default=Path("out"), help="where mm all / mm stress wrote their pages")
    for p in (bench, everything):
        p.add_argument("--out", type=Path, default=Path("out"))
    for p in (one, tour, arena):
        p.add_argument("--add", action="append", default=[], metavar="FILE.py:CLASS",
                       help="load an outside strategy (repeatable); see examples/example_bot.py")
    args = parser.parse_args(argv)
    added = [load_strategy(spec) for spec in getattr(args, "add", [])]

    if args.command == "run":
        cfg = load_scenario(args.scenario)
        if args.duration is not None:
            cfg = replace(cfg, duration_s=args.duration)
        if args.seed is not None:
            cfg = replace(cfg, seed=args.seed)
        if args.strategy not in STRATEGIES:
            parser.error(f"unknown strategy {args.strategy!r}; choose from {', '.join(STRATEGIES)}")
        result = run_scenario(cfg, {args.strategy: STRATEGIES[args.strategy]})
        for name, value in asdict(compute_metrics(result, args.strategy)).items():
            print(f"{name}: {value}")
        print(f"fill_log_hash: {result.fill_log_hash}")
    elif args.command == "tournament":
        seeds = list(range(FIRST_SEED, FIRST_SEED + args.seeds))
        _print_board(run_tournament(list(PRESETS), seeds, args.duration, KEYS + added))
    elif args.command == "stress":
        from mm.runner.stress import run_stress, write_stress

        if args.preset not in PRESETS:
            parser.error(f"--preset must be one of {', '.join(PRESETS)}")
        try:
            informed = tuple(int(x) for x in args.informed.split(","))
            latency = tuple(float(x) for x in args.latency_ms.split(","))
        except ValueError:
            parser.error("--informed and --latency-ms take comma-separated numbers")
        seeds = list(range(FIRST_SEED, FIRST_SEED + args.seeds))
        result = run_stress(args.preset, seeds, args.duration, ["glft_tox", "fixed"], informed, latency)
        print(f"stress map: {write_stress(result, args.out)}")
    elif args.command == "arena":
        from mm.runner.arena import run_arena, write_arena

        presets = [p for p in args.presets.split(",") if p]
        unknown = [p for p in presets if p not in PRESETS]
        if unknown or not presets:
            parser.error(f"--presets must be from {', '.join(PRESETS)}")
        seeds = list(range(FIRST_SEED, FIRST_SEED + args.seeds))
        result = run_arena(presets, seeds, args.duration, KEYS + added)
        print(f"{'#':>2}  {'strategy':14}{'rating':>8}{'W-D-L':>12}")
        for i, k in enumerate(result["leaderboard"], 1):
            rec = result["record"][k]
            print(f"{i:>2}  {k:14}{result['ratings'][k]:>8.0f}{rec['w']:>6}-{rec['d']}-{rec['l']}")
        print(f"arena: {write_arena(result, args.out)}")
    elif args.command == "serve":
        from mm.playground import bind_message, make_server

        server = make_server(host=args.host, port=args.port, out_dir=args.out)
        print(bind_message(args.host, server.server_address[1]))
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    elif args.command == "bench":
        _full(args.seeds, args.duration, args.out)
    else:
        seeds, duration = _fit_budget(remaining_budget(args.budget_s), args.duration)
        _full(seeds, duration, args.out)
    return 0


def entry() -> None:
    """Console-script entry point (`mm ...` after `pip install -e .`)."""
    raise SystemExit(main())
