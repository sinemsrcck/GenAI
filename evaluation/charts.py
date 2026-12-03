"""Result graphs and summary table for the experiment (report and slides 9-10).

Reads evaluation/results.csv (written by evaluation/compare.py) and writes into
evaluation/charts/:

- quality.png: success rate, acceptance case pass rate and requirement compliance per task
- cost.png:    time and estimated tokens per task (two separate axes, never a dual axis)
- summary.md:  the same numbers as a table

Nothing is drawn from made-up numbers: without results.csv the command stops.

    python -m evaluation.charts
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from evaluation.compare import RESULTS_PATH, read_csv, summarize

CHARTS_DIR = Path(__file__).resolve().parent / "charts"
# Fixed colour per system, so a system never changes colour between graphs.
SERIES = {"single": ("Single agent", "#257de0"), "multi": ("Multi agent", "#f47230")}
TEXT, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
TASK_LABELS = {"todo": "To-Do", "tip_calculator": "Tip calc.", "word_counter": "Word counter", "ALL": "All tasks"}

QUALITY = [("success_rate", "Success rate (all tests pass)", 100, "{:.0f}%"),
           ("mean_pass_rate", "Acceptance tests passed", 100, "{:.0f}%"),
           ("mean_criteria_ratio", "Requirements met", 100, "{:.0f}%")]
COST = [("mean_seconds", "Mean time (s)", 1, "{:.0f}"),
        ("mean_tokens", "Mean tokens (estimate)", 1, "{:,.0f}")]


def _task_order(summary: list) -> list:
    tasks = sorted({s["task_id"] for s in summary} - {"ALL"})
    return tasks + ["ALL"]


def _draw(summary: list, panels: list, title: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    by_key = {(s["system"], s["task_id"]): s for s in summary}
    tasks = _task_order(summary)
    systems = [s for s in SERIES if any(k[0] == s for k in by_key)]
    fig, axes = plt.subplots(len(panels), 1, figsize=(9, 2.6 * len(panels) + 0.8), squeeze=False)
    width = 0.36
    for ax, (key, label, scale, fmt) in zip(axes[:, 0], panels):
        top = 0.0
        for i, system in enumerate(systems):
            offset = (i - (len(systems) - 1) / 2) * (width + 0.02)
            for x, task in enumerate(tasks):
                row = by_key.get((system, task))
                if row is None:
                    continue
                value = row[key] * scale
                top = max(top, value)
                name, colour = SERIES[system]
                ax.bar(x + offset, value, width, color=colour, label=name if x == 0 else None, zorder=2)
                ax.annotate(fmt.format(value), (x + offset, value), xytext=(0, 3), textcoords="offset points",
                            ha="center", va="bottom", fontsize=9, color=TEXT)
        ax.set_title(label, loc="left", fontsize=11, color=TEXT)
        ax.set_xticks(range(len(tasks)), [TASK_LABELS.get(t, t) for t in tasks])
        ax.set_ylim(0, 118 if scale == 100 else (top or 1) * 1.2)
        ax.tick_params(colors=MUTED, labelsize=9, length=0)
        ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(MUTED)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.suptitle(title, x=0.02, ha="left", fontsize=13, color=TEXT)
    fig.legend(handles, labels, loc="upper right", ncol=len(labels), frameon=False, fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(path, dpi=200)
    plt.close(fig)


def summary_table(summary: list) -> str:
    lines = ["| System | Task | Runs | Success | Tests passed | Requirements met | Time (s) | LLM calls | Tokens (est.) |",
             "|---|---|---|---|---|---|---|---|---|"]
    order = _task_order(summary)
    for s in sorted(summary, key=lambda s: (order.index(s["task_id"]), list(SERIES).index(s["system"]))):
        lines.append(f"| {SERIES[s['system']][0]} | {TASK_LABELS.get(s['task_id'], s['task_id'])} | {s['runs']} "
                     f"| {s['success_rate']:.0%} | {s['mean_pass_rate']:.0%} | {s['mean_criteria_ratio']:.0%} "
                     f"| {s['mean_seconds']:.1f} | {s['mean_llm_calls']:.1f} | {s['mean_tokens']:,} |")
    return "\n".join(lines) + "\n"


def make_charts(results_path: Path = RESULTS_PATH, out_dir: Path = CHARTS_DIR) -> list:
    """Write the graphs and the table; return the written paths."""
    rows = read_csv(results_path)
    if not rows:
        raise ValueError(f"{results_path} has no result rows")
    unknown = {r["system"] for r in rows} - set(SERIES)
    if unknown:
        raise ValueError(f"unknown system(s) in the results: {sorted(unknown)}")
    summary = summarize(rows)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    quality, cost, table = out_dir / "quality.png", out_dir / "cost.png", out_dir / "summary.md"
    _draw(summary, QUALITY, "Quality: single agent vs multi agent", quality)
    _draw(summary, COST, "Cost: single agent vs multi agent", cost)
    table.write_text(summary_table(summary), encoding="utf-8")
    return [quality, cost, table]


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Graphs from the experiment results")
    parser.add_argument("--results", type=Path, default=RESULTS_PATH)
    parser.add_argument("--out", type=Path, default=CHARTS_DIR)
    args = parser.parse_args(argv)
    if not args.results.is_file():
        print(f"No results yet: {args.results} does not exist. Run: python -m evaluation.compare", file=sys.stderr)
        return 1
    for path in make_charts(args.results, args.out):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
