"""Single self-contained HTML report plus metrics.json."""
from __future__ import annotations

import base64
import html
import io
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from mm.analytics.metrics import MARKOUT_HORIZONS, mean_ci  # noqa: E402
from mm.runner.benchmark import (  # noqa: E402
    SweepResult, TournamentResult, leaderboard, paired_summary,
)

# colour follows the strategy, never its rank (CVD-validated categorical order)
COLOURS = {"glft_tox": "#2a78d6", "glft_plain": "#eb6834", "fixed": "#1baf7a", "penny": "#eda100"}
LABELS = {"glft_tox": "GLFT + toxicity (ours)", "glft_plain": "GLFT, no toxicity",
          "fixed": "Fixed spread", "penny": "Penny jumper"}
FIELDS = ["pnl_ticks", "sharpe", "max_drawdown_ticks", "inv_max_abs", "fill_ratio", "lots",
          "spread_captured_ticks", "adverse_cost_ticks"]


def _axes(title: str, ylabel: str, width: float = 9.0):
    fig, ax = plt.subplots(figsize=(width, 3.6), dpi=110, facecolor="#fcfcfb")
    ax.set_facecolor("#fcfcfb")
    ax.set_title(title, loc="left", fontsize=11, color="#0b0b0b")
    ax.set_ylabel(ylabel, color="#52514e")
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e6e5e1", linewidth=0.8)
    ax.set_axisbelow(True)
    return fig, ax


def _img(fig, alt: str) -> str:
    buffer = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buffer, format="png")
    plt.close(fig)
    data = base64.b64encode(buffer.getvalue()).decode()
    return f'<img src="data:image/png;base64,{data}" alt="{html.escape(alt)}">'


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


def _pnl_chart(data: dict, presets: list[str]) -> str:
    fig, ax = _axes("Solo PnL by market regime (mean, 95% CI)", "ticks")
    keys = list(data["sweep"])
    width = 0.8 / len(keys)
    for i, key in enumerate(keys):
        cells = [data["sweep"][key][p]["pnl_ticks"] for p in presets]
        xs = [j + (i - (len(keys) - 1) / 2) * width for j in range(len(presets))]
        ax.bar(xs, [c["mean"] for c in cells], width * 0.9, color=COLOURS[key], label=LABELS[key],
               yerr=[c["hi"] - c["mean"] for c in cells], error_kw={"elinewidth": 1})
    ax.set_xticks(range(len(presets)), presets)
    ax.axhline(0, color="#52514e", linewidth=0.8)
    ax.legend(frameon=False, ncols=2, fontsize=8)
    return _img(fig, "PnL by regime")


def _inventory_chart(sweep: SweepResult) -> str:
    fig, ax = _axes("Inventory over one trending run", "lots")
    for key, path in sweep.inventory_example.items():
        ax.step([t / 1e9 for t, _ in path], [p for _, p in path], where="post",
                color=COLOURS[key], linewidth=2 if key == "glft_tox" else 1.2, label=LABELS[key])
    ax.set_xlabel("seconds", color="#52514e")
    ax.legend(frameon=False, ncols=2, fontsize=8)
    return _img(fig, "Inventory path")


def _markout_chart(data: dict) -> str:
    fig, ax = _axes("Markout per lot after our fills (all regimes)", "ticks", 6.5)
    horizons = list(MARKOUT_HORIZONS)
    for key, cells in data["sweep"].items():
        ys = [sum(c[f"markout_{h}"]["mean"] for c in cells.values()) / len(cells) for h in horizons]
        ax.plot(horizons, ys, marker="o", markersize=7, linewidth=2, color=COLOURS[key],
                label=LABELS[key])
    ax.legend(frameon=False, fontsize=8)
    return _img(fig, "Markout curve")


def _calibration_chart(sweep: SweepResult) -> str:
    fig, ax = _axes("Toxicity estimate vs true informed share (one dot per run)",
                    "mean estimated alpha", 6.5)
    points = [(m.informed_share_true, m.alpha_pred_mean)
              for metrics in sweep.table.get("glft_tox", {}).values() for m in metrics
              if m.alpha_pred_mean is not None]
    if points:
        ax.scatter(*zip(*points), s=30, color=COLOURS["glft_tox"], edgecolors="#fcfcfb")
    ax.set_xlabel("share of our fills against informed or sniper traders", color="#52514e")
    return _img(fig, "Toxicity calibration")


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
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Market-making benchmark</title><style>
body{{font:14px system-ui,sans-serif;background:#f9f9f7;color:#0b0b0b;max-width:1040px;margin:24px auto;padding:0 16px}}
img{{max-width:100%;display:block;margin:16px 0}} table{{border-collapse:collapse;margin:8px 0;background:#fcfcfb}}
td,th{{border:1px solid #e6e5e1;padding:4px 10px;text-align:right}} td:first-child,th:first-child{{text-align:left}}
</style></head><body>
<h1>Adversarial market-making benchmark</h1>
<p>PnL is marked to the simulator's true value. All numbers come from this simulator, not a real market.</p>
<h2>Tournament: all strategies in one book</h2>{board}
<h2>Solo sweep</h2>{_pnl_chart(data, sweep.presets)}{_inventory_chart(sweep)}{_markout_chart(data)}
{_calibration_chart(sweep)}
<h2>Ablation: does the toxicity layer help?</h2>
<p>Paired on identical seeds. "vs rivals": each version trades alone against the fixed-spread and
penny-jumping bots, so the two versions never share flow.</p>{ablation_table}
<h2>Detail</h2>{detail}<h2>Environment</h2>{env}</body></html>"""
    path = out_dir / "report.html"
    path.write_text(page, encoding="utf-8")
    return path
