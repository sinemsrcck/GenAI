"""Single-agent baseline for the experiment.

One LLM call turns the task request (evaluation/acceptance/tasks/<id>.json, the same text the
multi-agent system gets) into the app files. No planning, testing, review or revision. The app
is then scored with the same independent acceptance tests as the multi-agent system.

LLM contract: any callable ``llm(prompt: str) -> str`` (same as every agent; core/llm.py).
``llm(prompt)`` gives no token counts, so ``est_tokens`` is an estimate (characters / 4) for
prompt + response. If the LLM client later reports real usage, pass ``usage`` to
``run_baseline`` and it is used instead.

    python -m evaluation.baseline todo         # needs core/llm.py
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable, Optional

from core.schemas import LLMCallable, SchemaValidationError, validate_output
from evaluation.acceptance import load_task, run_acceptance

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "baseline.txt"
_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*)\n\s*```\s*$", re.DOTALL)


class BaselineError(Exception):
    """Raised when the baseline model output cannot be turned into files."""


def estimate_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def build_prompt(request: str, template: Optional[str] = None) -> str:
    if not isinstance(request, str) or not request.strip():
        raise BaselineError("request must be a non-empty string.")
    if template is None:
        template = DEFAULT_PROMPT_PATH.read_text(encoding="utf-8")
    return _PLACEHOLDER.sub(lambda m: {"REQUEST": request}.get(m.group(1), m.group(0)), template)


def parse_response(raw: str) -> list:
    """Return the files list. One surrounding ``` fence is tolerated."""
    if not isinstance(raw, str):
        raise BaselineError(f"LLM response must be a string, got {type(raw).__name__}.")
    m = _FENCE.match(raw)
    text = m.group(1) if m else raw
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise BaselineError(f"LLM response is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or "files" not in data:
        raise BaselineError("LLM response must be a JSON object with a 'files' key.")
    try:
        files = validate_output("files", data["files"])
    except SchemaValidationError as exc:
        raise BaselineError(f"LLM response does not match the files schema: {exc}") from exc
    paths = [f["path"] for f in files]
    if len(set(paths)) != len(paths):
        raise BaselineError("LLM response has duplicate file paths.")
    if "index.html" not in paths:
        raise BaselineError("LLM response must include 'index.html'.")
    return files


class BaselineAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(self, request: str) -> dict:
        """Returns ``{"files", "prompt", "raw"}``; raises BaselineError on bad output."""
        prompt = build_prompt(request, self.prompt_template)
        try:
            raw = self.llm(prompt)
        except Exception as exc:
            raise BaselineError(f"LLM call failed: {exc}") from exc
        return {"files": parse_response(raw), "prompt": prompt, "raw": raw}


def run_baseline(task_id: str, llm: LLMCallable, *, run: int = 1, runner=None,
                 clock: Callable[[], float] = time.monotonic, usage: Optional[Callable[[], int]] = None) -> dict:
    """Build the task's app with the single agent and score it. Never raises for a bad model answer.

    Returns one results row (see evaluation/compare.py): system, task_id, run, passed,
    passed_cases, total_cases, pass_rate, criteria_met, total_criteria, seconds, llm_calls,
    est_tokens, error; plus ``files`` for saving the generated app.
    """
    task = load_task(task_id)
    start = clock()
    error = None
    files = []
    prompt = raw = ""
    try:
        out = BaselineAgent(llm).run(task["request"])
        files, prompt, raw = out["files"], out["prompt"], out["raw"]
    except BaselineError as exc:
        error = str(exc)
        prompt = build_prompt(task["request"])
    seconds = clock() - start  # generation time only; the browser tests are not counted

    if files:
        score = run_acceptance(task_id, files, runner=runner)
        error = error or score["error"]
    else:
        score = {"passed": False, "passed_cases": 0, "total_cases": len(task["cases"]), "pass_rate": 0.0,
                 "criteria_met": 0, "total_criteria": len(task["criteria"])}
    tokens = usage() if usage else estimate_tokens(prompt) + estimate_tokens(raw if isinstance(raw, str) else "")
    return {
        "system": "single",
        "task_id": task_id,
        "run": run,
        "passed": score["passed"],
        "passed_cases": score["passed_cases"],
        "total_cases": score["total_cases"],
        "pass_rate": score["pass_rate"],
        "criteria_met": score["criteria_met"],
        "total_criteria": score["total_criteria"],
        "seconds": round(seconds, 2),
        "llm_calls": 1,
        "est_tokens": tokens,
        "error": error,
        "files": files,
    }


if __name__ == "__main__":  # pragma: no cover - needs a real LLM
    import sys

    from core.llm import llm as real_llm  # Ceren's module

    for task_id in sys.argv[1:]:
        row = run_baseline(task_id, real_llm)
        row.pop("files")
        print(json.dumps(row, ensure_ascii=False))
