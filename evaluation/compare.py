"""Single-agent vs multi-agent experiment: 3 tasks x 3 runs per system.

Each system is a function ``system(task_id, run) -> row`` that builds the app and scores it
with the independent acceptance tests (evaluation/acceptance). ``evaluation.baseline.run_baseline``
is the single-agent system. The multi-agent system is ``multi_agent_system`` below; it calls
Ceren's ``run_project`` once core/orchestrator.py exists.

Rows are written to evaluation/results.csv (one line per system x task x run) and summarized
per system and task: success rate (all acceptance cases passed), mean case pass rate, mean
criteria met (requirement compliance), mean seconds, mean LLM calls and mean tokens.

The generated apps are saved under evaluation/runs/<system>/<task>/run<n>/ so they can be
opened and shown in the report.

    python -m evaluation.compare                      # needs core/llm.py and core/orchestrator.py
    python -m evaluation.compare --systems single     # only core/llm.py
    python -m evaluation.charts                       # graphs from results.csv
"""

from __future__ import annotations

import argparse
import csv
import importlib
import shutil
import statistics
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from core.schemas import validate_output
from evaluation.acceptance import list_tasks, load_task, run_acceptance
from evaluation.baseline import run_baseline

RESULTS_PATH = Path(__file__).resolve().parent / "results.csv"
RUNS_DIR = Path(__file__).resolve().parent / "runs"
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
                reason = _failure_reason(final.get("logs") or [])
                if reason:
                    error += f" ({reason})"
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


def _failure_reason(logs: list) -> Optional[str]:
    """The stage that stopped run_project, from its logs (e.g. 'Developer failed.')."""
    for message in reversed(logs):
        if not isinstance(message, str):
            continue
        if message.startswith("Project "):
            if "time budget" in message or "limit" in message:
                return message
            continue
        if "failed" in message or "stopped" in message:
            return message
    return None


def save_app(files: list, folder: Path) -> None:
    """Write one generated app, replacing an earlier run in the same folder."""
    files = validate_output("files", files)  # rejects absolute paths and '..'
    if folder.exists():
        shutil.rmtree(folder)
    for f in files:
        target = folder / PurePosixPath(f["path"].replace("\\", "/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f["content"], encoding="utf-8")


def run_experiment(systems: dict, tasks: Optional[list] = None, repeats: int = 3,
                   results_path: Optional[Path] = RESULTS_PATH, log: Callable[[str], None] = print,
                   runs_dir: Optional[Path] = None, pause: float = 0.0,
                   sleep: Callable[[float], None] = time.sleep) -> list:
    """Run every system on every task ``repeats`` times; return the rows.

    The CSV is rewritten after every run, so a crash half way keeps the finished runs. A system
    that raises gets a failed row. With ``runs_dir`` the generated apps are saved there.
    """
    tasks = tasks or list_tasks()
    rows = []
    for task_id in tasks:
        for run in range(1, repeats + 1):
            for name, system in systems.items():
                if rows and pause > 0:  # spread requests out to stay under the API rate limit
                    sleep(pause)
                try:
                    result = system(task_id, run)
                except Exception as exc:
                    task = load_task(task_id)
                    result = {"task_id": task_id, "run": run, "passed": False, "passed_cases": 0,
                              "total_cases": len(task["cases"]), "pass_rate": 0.0, "criteria_met": 0,
                              "total_criteria": len(task["criteria"]), "seconds": 0.0, "llm_calls": 0,
                              "est_tokens": 0, "error": f"{type(exc).__name__}: {exc}"}
                row = {k: result.get(k) for k in COLUMNS}
                row["system"] = name
                if runs_dir is not None and result.get("files"):
                    try:
                        save_app(result["files"], Path(runs_dir) / name / task_id / f"run{run}")
                    except Exception as exc:  # a bad generated path must not stop the experiment
                        log(f"could not save the app: {exc}")
                rows.append(row)
                if results_path is not None:
                    write_csv(rows, results_path)
                log(f"{name} {task_id} run {run}: {row['passed_cases']}/{row['total_cases']} cases, "
                    f"{row['seconds']}s" + (f" ({row['error']})" if row["error"] else ""))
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


def _require(module: str, attribute: str):
    try:
        return getattr(importlib.import_module(module), attribute)
    except (ImportError, AttributeError) as exc:
        raise SystemExit(f"{module}.{attribute} is not available yet (Ceren's module): {exc}") from exc


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Single-agent vs multi-agent experiment")
    parser.add_argument("--systems", nargs="+", choices=["single", "multi"], default=["single", "multi"])
    parser.add_argument("--tasks", nargs="+", choices=list_tasks())
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--results", type=Path, default=RESULTS_PATH)
    parser.add_argument("--pause", type=float, default=0.0,
                        help="seconds to wait between runs (free API tiers have per-minute limits)")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")

    llm = _require("core.llm", "llm")
    systems = {}
    if "single" in args.systems:
        systems["single"] = lambda task_id, run: run_baseline(task_id, llm, run=run)
    if "multi" in args.systems:
        systems["multi"] = multi_agent_system(llm, run_project=_require("core.orchestrator", "run_project"))
    rows = run_experiment(systems, tasks=args.tasks, repeats=args.repeats,
                          results_path=args.results, runs_dir=RUNS_DIR, pause=args.pause)
    for line in summarize(rows):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
