"""Single self-contained HTML report plus metrics.json."""
from __future__ import annotations

import html
import json
from pathlib import Path

from mm.analytics.metrics import MARKOUT_HORIZONS, mean_ci
from mm.runner.benchmark import (
    SweepResult, TournamentResult, leaderboard, paired_summary,
)

# colour follows the strategy, never its rank (CVD-validated categorical order)
COLOURS = {"glft_tox": "#2a78d6", "glft_plain": "#eb6834", "fixed": "#1baf7a", "penny": "#eda100"}
LABELS = {"glft_tox": "GLFT + toxicity (ours)", "glft_plain": "GLFT, no toxicity",
          "fixed": "Fixed spread", "penny": "Penny jumper"}
FIELDS = ["pnl_ticks", "sharpe", "max_drawdown_ticks", "inv_max_abs", "fill_ratio", "lots",
          "spread_captured_ticks", "adverse_cost_ticks"]


def _table(headers, rows) -> str:
    head = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>" for row in rows
    )
    return f"<table><tr>{head}</tr>{body}</table>"


def summarise_ablation(ablation: dict | None) -> dict:
    if not ablation:
        return {}
    return {mode: paired_summary([r[2] for r in rows], [r[3] for r in rows])
            for mode, rows in ablation.items()}


def summarise(sweep: SweepResult, tour: TournamentResult, perf: dict) -> dict:
    cells = {}
    for key, by_preset in sweep.table.items():
        cells[key] = {}
        for preset, metrics in by_preset.items():
            cell = {}
            for name in FIELDS:
                mean, lo, hi = mean_ci([getattr(m, name) for m in metrics])
                cell[name] = {"mean": mean, "lo": lo, "hi": hi}
            for horizon in MARKOUT_HORIZONS:
                cell[f"markout_{horizon}"] = {"mean": mean_ci([m.markouts[horizon] for m in metrics])[0]}
            cells[key][preset] = cell
    return {
        "environment": {"presets": sweep.presets, "seeds": len(sweep.seeds),
                        "duration_s": sweep.duration_s, **perf},
        "sweep": cells,
        "tournament": leaderboard(tour),
    }


TEMPLATE = Path(__file__).with_name("report_template.html")


def chart_data(data: dict, sweep: SweepResult) -> dict:
    """Everything the in-page charts draw, as plain JSON."""
    keys = list(data["sweep"])
    return {
        "presets": sweep.presets,
        "labels": {k: LABELS[k] for k in keys},
        "pnl": {k: [{"preset": p, **{f: round(data["sweep"][k][p]["pnl_ticks"][f], 1)
                                    for f in ("mean", "lo", "hi")}} for p in sweep.presets]
                for k in keys},
        "inventory": {k: [[round(t / 1e9, 3), q] for t, q in path]
                      for k, path in sweep.inventory_example.items()},
        "inventory_duration": sweep.duration_s,
        "markout": {k: [{"h": h, "v": round(sum(c[f"markout_{h}"]["mean"] for c in cells.values())
                                            / len(cells), 3)} for h in MARKOUT_HORIZONS]
                    for k, cells in data["sweep"].items()},
        "calibration": [[round(m.informed_share_true, 4), round(m.alpha_pred_mean, 4)]
                        for metrics in sweep.table.get("glft_tox", {}).values() for m in metrics
                        if m.alpha_pred_mean is not None],
    }


def write_report(
    sweep: SweepResult, tour: TournamentResult, perf: dict, out_dir: Path,
    ablation: dict | None = None,
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data = summarise(sweep, tour, perf)
    data["ablation"] = summarise_ablation(ablation)
    (out_dir / "metrics.json").write_text(json.dumps(data, indent=2), encoding="utf-8")

    board = _table(
        ["strategy", "mean PnL (ticks)", "95% CI", "Sharpe/h", "mean peak |inventory|"],
        [[LABELS[r["strategy"]], f"{r['mean_pnl']:.0f}", f"{r['ci_low']:.0f} to {r['ci_high']:.0f}",
          f"{r['mean_sharpe']:.1f}", f"{r['mean_abs_inventory_max']:.0f}"]
         for r in data["tournament"]],
    )
    detail = _table(
        ["strategy", "regime", "PnL", "Sharpe/h", "max drawdown", "peak |q|", "capture/lot",
         "markout 1s", "adverse cost"],
        [[LABELS[key], preset, *(f"{cell[n]['mean']:.2f}" for n in (
            "pnl_ticks", "sharpe", "max_drawdown_ticks", "inv_max_abs", "spread_captured_ticks",
            "markout_1s", "adverse_cost_ticks"))]
         for key, cells in data["sweep"].items() for preset, cell in cells.items()],
    )
    ablation_table = _table(
        ["setting", "runs", "mean PnL difference (ours - no toxicity)", "95% CI", "ours wins",
         "worst 5% avg: ours", "worst 5% avg: no toxicity"],
        [[mode.replace("_", " "), s["n"], f"{s['mean_diff']:+.0f}",
          f"{s['ci_low']:+.0f} to {s['ci_high']:+.0f}", f"{s['win_rate']:.0%}",
          f"{s['worst5_a']:.0f}", f"{s['worst5_b']:.0f}"]
         for mode, s in data["ablation"].items()],
    )
    env = _table(["parameter", "value"], list(data["environment"].items()))
    charts = json.dumps(chart_data(data, sweep), separators=(",", ":")).replace("</", r"<\/")
    page = (TEMPLATE.read_text(encoding="utf-8")
            .replace("__BOARD__", board).replace("__ABLATION__", ablation_table)
            .replace("__DETAIL__", detail).replace("__ENV__", env)
            .replace("__REPORT_DATA__", charts))
    path = out_dir / "report.html"
    path.write_text(page, encoding="utf-8")
    return path
