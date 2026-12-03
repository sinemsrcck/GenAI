"""Independent acceptance tests for the experiment tasks (single-agent vs multi-agent).

Each task in ``tasks/<id>.json`` has:

- ``request``: the natural-language request given to BOTH systems, word for word. It names
  the data-testid values the app must use, so the tests below can find the elements in
  whatever app either system builds.
- ``criteria``: the acceptance criteria the tests measure.
- ``test_ids`` and ``cases``: hand-written test cases in the QA step format
  (core.schemas "test_cases"). They are never shown to either system.

``run_acceptance`` executes the cases in a real headless browser with İrem's
testing/runner.py, so both systems are scored by the same code. ``reference/<id>/`` holds a
hand-written app per task that passes every case; it proves the tests themselves are right.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from core.schemas import SchemaValidationError, validate_output

ACCEPTANCE_DIR = Path(__file__).resolve().parent
TASKS_DIR = ACCEPTANCE_DIR / "tasks"
REFERENCE_DIR = ACCEPTANCE_DIR / "reference"

_TASK_KEYS = {"id", "title", "request", "criteria", "test_ids", "cases"}


class AcceptanceError(Exception):
    """Raised when a task definition is missing or malformed."""


def list_tasks() -> list:
    """Task ids, sorted."""
    return sorted(p.stem for p in TASKS_DIR.glob("*.json"))


def load_task(task_id: str) -> dict:
    """Load and check one task definition."""
    path = TASKS_DIR / f"{task_id}.json"
    if task_id not in list_tasks():
        raise AcceptanceError(f"unknown task {task_id!r}; expected one of {list_tasks()}")
    try:
        task = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AcceptanceError(f"cannot read {path.name}: {exc}") from exc

    if not isinstance(task, dict) or set(task) != _TASK_KEYS:
        raise AcceptanceError(f"{path.name}: keys must be exactly {sorted(_TASK_KEYS)}")
    if task["id"] != task_id:
        raise AcceptanceError(f"{path.name}: id {task['id']!r} does not match the file name")
    try:
        validate_output("requirements", {"id": task_id, "description": task["request"],
                                         "acceptance_criteria": task["criteria"]})
        validate_output("test_cases", {"cases": task["cases"]})
    except SchemaValidationError as exc:
        raise AcceptanceError(f"{path.name}: {exc}") from exc

    known_ids = set(task["test_ids"].values())
    for tid in known_ids:
        if f"'{tid}'" not in task["request"]:
            raise AcceptanceError(f"{path.name}: test id {tid!r} is not named in the request")
    criteria = {c["id"] for c in task["criteria"]}
    covered = set()
    case_ids = set()
    for case in task["cases"]:
        if case["id"] in case_ids:
            raise AcceptanceError(f"{path.name}: duplicate case id {case['id']!r}")
        case_ids.add(case["id"])
        if case["criterion_id"] not in criteria:
            raise AcceptanceError(f"{path.name}: case {case['id']!r} has unknown criterion {case['criterion_id']!r}")
        covered.add(case["criterion_id"])
        for step in case["steps"]:
            if "test_id" in step and step["test_id"] not in known_ids:
                raise AcceptanceError(f"{path.name}: case {case['id']!r} uses unknown test id {step['test_id']!r}")
    if covered != criteria:
        raise AcceptanceError(f"{path.name}: criteria without a case: {sorted(criteria - covered)}")
    return task


def load_app(folder) -> list:
    """Read an app folder into the shared ``files`` shape (path relative to the folder)."""
    folder = Path(folder)
    files = [{"path": p.relative_to(folder).as_posix(), "content": p.read_text(encoding="utf-8")}
             for p in sorted(folder.rglob("*"))
             if p.is_file() and not any(part.startswith(".") for part in p.relative_to(folder).parts)]
    return validate_output("files", files)


def run_acceptance(task_id: str, files: list, runner=None) -> dict:
    """Score an app on one task. Never raises for a broken app: it just scores 0.

    Returns ``{"task_id", "passed", "passed_cases", "total_cases", "pass_rate",
    "criteria_met", "total_criteria", "test_report", "error"}``. A criterion is met when all
    of its cases pass. ``error`` is None unless the app could not be run at all.
    """
    task = load_task(task_id)
    total = len(task["cases"])
    result = {
        "task_id": task_id, "passed": False, "passed_cases": 0, "total_cases": total, "pass_rate": 0.0,
        "criteria_met": 0, "total_criteria": len(task["criteria"]), "test_report": None, "error": None,
    }
    if runner is None:
        from testing.runner import TestRunner  # needs Playwright; imported only when tests really run
        runner = TestRunner()
    try:
        report = runner.run(files, task["cases"])
    except Exception as exc:  # bad files, browser could not start, ...
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    passed_ids = {c["id"] for c in report["cases"] if c["status"] == "passed"}
    criteria_ok = {c["id"]: True for c in task["criteria"]}
    for case in task["cases"]:
        if case["id"] not in passed_ids:
            criteria_ok[case["criterion_id"]] = False
    result.update(
        passed=len(passed_ids) == total,
        passed_cases=len(passed_ids),
        pass_rate=round(len(passed_ids) / total, 4),
        criteria_met=sum(criteria_ok.values()),
        test_report=report,
    )
    return result
