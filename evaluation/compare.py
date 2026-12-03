"""Single-agent vs multi-agent experiment: 3 tasks x 3 runs per system.

Each system is a function ``system(task_id, run) -> row`` that builds the app and scores it
with the independent acceptance tests (evaluation/acceptance). ``evaluation.baseline.run_baseline``
is the single-agent system. The multi-agent system is ``multi_agent_system`` below; it calls
Ceren's ``run_project`` once core/orchestrator.py exists.

Rows are written to evaluation/results.csv (one line per system x task x run) and summarized
per system and task: success rate (all acceptance cases passed), mean case pass rate, mean
criteria met (requirement compliance), mean seconds, mean LLM calls and mean tokens.

    python -m evaluation.compare            # needs core/llm.py and core/orchestrator.py
"""

from __future__ import annotations

import csv
import statistics
import time
from pathlib import Path
from typing import Callable, Optional

from evaluation.acceptance import list_tasks, load_task, run_acceptance

RESULTS_PATH = Path(__file__).resolve().parent / "results.csv"
COLUMNS = ["system", "task_id", "run", "passed", "passed_cases", "total_cases", "pass_rate",
           "criteria_met", "total_criteria", "seconds", "llm_calls", "est_tokens", "error"]

System = Callable[[str, int], dict]


def counting_llm(llm: Callable[[str], str]):
    """Wrap an llm callable; returns (wrapped, stats) where stats counts calls and estimated tokens."""
    stats = {"calls": 0, "chars": 0}

    def wrapped(prompt: str) -> str:
        stats["calls"] += 1
        stats["chars"] += len(prompt)
        out = llm(prompt)
        stats["chars"] += len(out) if isinstance(out, str) else 0
        return out
    return wrapped, stats


def multi_agent_system(llm: Callable[[str], str], run_project: Optional[Callable] = None,
                       runner=None, clock: Callable[[], float] = time.monotonic) -> System:
    """Build the multi-agent system for the experiment.

    ``run_project(request, llm=...)`` must return a final_result (core.schemas) whose ``files``
    are the generated app. The exact signature is Ceren's; adapt the call below when it is fixed.
    """
    def system(task_id: str, run: int) -> dict:
        nonlocal run_project
        if run_project is None:
            from core.orchestrator import run_project as rp  # Ceren's module
            run_project = rp
        task = load_task(task_id)
        wrapped, stats = counting_llm(llm)
        start = clock()
        error = None
        files = []
        try:
            final = run_project(task["request"], llm=wrapped)
            files = final.get("files") or []
            if final.get("status") != "success":
                error = f"run_project status: {final.get('status')}"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        seconds = clock() - start
        score = run_acceptance(task_id, files, runner=runner) if files else None
        return {
            "system": "multi", "task_id": task_id, "run": run,
            "passed": bool(score and score["passed"]),
            "passed_cases": score["passed_cases"] if score else 0,
            "total_cases": len(task["cases"]),
            "pass_rate": score["pass_rate"] if score else 0.0,
            "criteria_met": score["criteria_met"] if score else 0,
            "total_criteria": len(task["criteria"]),
            "seconds": round(seconds, 2),
            "llm_calls": stats["calls"],
            "est_tokens": (stats["chars"] + 3) // 4,
            "error": error or (score and score["error"]),
            "files": files,
        }
    return system


def run_experiment(systems: dict, tasks: Optional[list] = None, repeats: int = 3,
                   results_path: Optional[Path] = RESULTS_PATH, log: Callable[[str], None] = print) -> list:
    """Run every system on every task ``repeats`` times; write the CSV; return the rows."""
    tasks = tasks or list_tasks()
    rows = []
    for task_id in tasks:
        for run in range(1, repeats + 1):
            for name, system in systems.items():
                row = system(task_id, run)
                row = {k: row.get(k) for k in COLUMNS}
                row["system"] = name
                rows.append(row)
                log(f"{name} {task_id} run {run}: {row['passed_cases']}/{row['total_cases']} cases, "
                    f"{row['seconds']}s" + (f" ({row['error']})" if row["error"] else ""))
    if results_path is not None:
        write_csv(rows, results_path)
    return rows


def write_csv(rows: list, path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "" if row.get(k) is None else row.get(k) for k in COLUMNS})


def read_csv(path: Path = RESULTS_PATH) -> list:
    ints = {"run", "passed_cases", "total_cases", "criteria_met", "total_criteria", "llm_calls", "est_tokens"}
    floats = {"pass_rate", "seconds"}
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for raw in csv.DictReader(fh):
            row = dict(raw)
            for k in ints:
                row[k] = int(row[k])
            for k in floats:
                row[k] = float(row[k])
            row["passed"] = row["passed"] == "True"
            row["error"] = row["error"] or None
            rows.append(row)
    return rows


def summarize(rows: list) -> list:
    """One summary line per (system, task) and per system over all tasks (task_id "ALL")."""
    groups = {}
    for row in rows:
        for key in ((row["system"], row["task_id"]), (row["system"], "ALL")):
            groups.setdefault(key, []).append(row)
    out = []
    for (system, task_id), group in sorted(groups.items()):
        out.append({
            "system": system,
            "task_id": task_id,
            "runs": len(group),
            "success_rate": round(sum(r["passed"] for r in group) / len(group), 4),
            "mean_pass_rate": round(statistics.mean(r["pass_rate"] for r in group), 4),
            "mean_criteria_ratio": round(statistics.mean(r["criteria_met"] / r["total_criteria"] for r in group), 4),
            "mean_seconds": round(statistics.mean(r["seconds"] for r in group), 2),
            "mean_llm_calls": round(statistics.mean(r["llm_calls"] for r in group), 2),
            "mean_tokens": round(statistics.mean(r["est_tokens"] for r in group)),
        })
    return out


if __name__ == "__main__":  # pragma: no cover - needs a real LLM and the orchestrator
    from core.llm import llm  # Ceren's module
    from evaluation.baseline import run_baseline

    rows = run_experiment({
        "single": lambda task_id, run: run_baseline(task_id, llm, run=run),
        "multi": multi_agent_system(llm),
    })
    for line in summarize(rows):
        print(line)
